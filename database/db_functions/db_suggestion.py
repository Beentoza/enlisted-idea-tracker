"""Слой БД для нарезки тем на предложения (шаг 6 «архитектора»).

ЗАСТОЛБЛЕНИЕ
    От двух раннеров на одной теме спасает не значение статуса, а захват:
    with_for_update(skip_locked=True) на отборе + UPDATE model в той же
    транзакции (getter + update_topic внутри одной UnitOfWork). Второй процесс
    заблокированную строку пропустит, а когда лок снимется — у неё уже
    model IS NOT NULL, и в отбор она не попадёт.

КОММИТ — ЗА UnitOfWork
    Функции делают только execute (контракт database/uow.py:3). Захват и запись
    результата обязаны лежать внутри ОДНОЙ UoW каждый, иначе между SELECT и
    UPDATE появляется окно.
"""
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete, func, exists, or_

import constants
from database.models.Topics import Topic
from database.models.Posts import Post
from database.models.Suggestions import Suggestion
from database.models.SuggestionPatchnote import SuggestionPatchnote
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.PatchNotes import PatchNote
from database.models.Updates import Update
from helpers.logger import internal_logger as logger


# Свободная тема: не застолблена, не разобрана и не исчерпала попытки.
# status IS NOT TRUE, а не != True: NULL в сравнении дал бы NULL, и свежая
# тема выпала бы из отбора. Тот же набор, что _FREE у db_authorpart.
_FREE = (
    Topic.category_id.in_(constants.SUG_CATS),
    Topic.cut_model.is_(None),
    Topic.cut_status.is_not(True),
    Topic.cut_retries < constants.MAX_CUT_RETRIES,
)

_COLS = (
    Topic.topic_id,
    Topic.cut_tokens_input.label("tokens_input"),
    Topic.cut_tokens_output.label("tokens_output"),
)

_PENDING_PAIR = (
    SuggestionCandidate.ce_score >= constants.SCORE_JUDGE_MIN,
    ~exists().where(SuggestionPatchnote.suggestion_id == SuggestionCandidate.suggestion_id,
                    SuggestionPatchnote.patchnote_id == SuggestionCandidate.patchnote_id),
)

_JUDGE_FREE = (
    or_(Suggestion.judge_model.is_(None), Suggestion.judge_status.is_not(None)),
    Suggestion.judge_retries < constants.MAX_JUDGE_RETRIES,
    exists().where(SuggestionCandidate.suggestion_id == Suggestion.id, *_PENDING_PAIR),
    ~exists().where(SuggestionCandidate.suggestion_id == Suggestion.id,
                    SuggestionCandidate.ce_score.is_(None)),
)


# --------------------------------------------------------------------------
# GETTERS — отбор и застолбление
# --------------------------------------------------------------------------

def get_topic_for_cut(session, tokens_input, tokens_output):
    """Свободная тема, влезающая в бюджет модели. Одна тема = один запрос.

    Добора нет и быть не должно: батч складывает ответы нескольких тем в один
    JSON, и обрезка по потолку вывода срезала бы хвост — темы, которые модель
    уже разобрала.

    ORDER BY topic_id, а не по тяжести: полос здесь нет — резать всё равно
    одной Геммой, — а стабильный порядок делает прогон воспроизводимым.

    Строгое «меньше», как у get_initial_giant_part: тема ровно в потолок не
    оставляет места промпту.

    Возвращает (topic_id, tokens_input, tokens_output) или None, если свободных
    тем не осталось. ТЕЛО темы этот модуль не отдаёт: посты живут в posts, их
    собирает отдельный коллектор — по той же границе, по которой collect_posts
    отделён от select_parts.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   Topic.cut_tokens_input < tokens_input,
                   Topic.cut_tokens_output < tokens_output)
            .order_by(Topic.topic_id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_topic_body(session, topic_id):
    """Тело захваченной темы: заголовок и первый пост — то, что уйдёт в модель.

    Отдельным запросом, а не колонками в get_topic_for_cut: тот отбор держит
    блокировку до конца транзакции застолбления, и таскать в ней два Text-поля
    незачем — при пяти воркерах она обязана быть лёгкой.

    Предикаты _FREE тут не повторяются: тему уже застолбил вызывающий, по ним
    она бы и не нашлась.
    """
    logger.debug("Called function")
    stmt = (select(Topic.title, Post.cooked, Post.text_clean)
            .join(Post, Post.topic_id == Topic.topic_id)
            .where(Topic.topic_id == topic_id, Post.post_number == 1)
            .order_by(Post.forum_post_id)
            .limit(1))
    return session.execute(stmt).first()


def get_bugged_topics(session, timer):
    """Сироты: тема застолблена (model проставлен), но статус так и не пришёл.

    Тот же предикат, что у get_bugged_parts: status IS NOT TRUE AND model IS
    NOT NULL AND created_at < cutoff. created_at ставит update_topic в момент
    запроса, поэтому «висит дольше timer минут» считается именно от запроса.

    with_for_update(skip_locked=True) — не копия из селекторов, а защита от
    гонки сметателя с ЖИВЫМ раннером: без блокировки между SELECT и UPDATE
    есть окно, в котором тему можно отпустить, раннер тут же застолбит её
    заново, а второй сметатель со устаревшим списком снимет свежее
    застолбление — и одна тема уедет в модель дважды.
    """
    logger.debug("Called function")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = session.execute(
        select(Topic.topic_id)
        .where(Topic.cut_status.is_not(True),
               Topic.cut_model.is_not(None),
               Topic.cut_started_at < cutoff)
        .order_by(Topic.topic_id)
        .with_for_update(skip_locked=True)
    ).all()
    return rows


def get_topics_without_budget(session):
    logger.debug("Called function")
    first_post = (select(Post.cooked, Post.text_clean)
                  .where(Post.topic_id == Topic.topic_id, Post.post_number == 1)
                  .order_by(Post.forum_post_id)
                  .limit(1)
                  .lateral())
    stmt = (select(Topic.topic_id, Topic.title, first_post.c.cooked, first_post.c.text_clean)
            .join(first_post, first_post.c.cooked.is_not(None))
            .where(Topic.category_id.in_(constants.SUG_CATS),
                   Topic.title.is_not(None),
                   Topic.cut_tokens_input.is_(None))
            .order_by(Topic.topic_id))
    return session.execute(stmt).all()


# --------------------------------------------------------------------------
# SETTERS
# --------------------------------------------------------------------------

def set_cut_budgets(session, rows):
    logger.debug("Called function")
    session.execute(update(Topic), rows)
    return len(rows)


def update_topic(session, topic_id, model):
    """Застолбить тему: проставить model и время запроса.

    created_at — не «когда создана строка», а «когда тема ушла в модель». По
    нему сметатель считает, что тема зависла, поэтому ставить его обязан тот же
    UPDATE, что проставляет model, — иначе между ними есть окно, в котором тема
    застолблена и невидима сметателю.
    """
    logger.debug("Called function")
    result = session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_model=model, cut_started_at=datetime.now(timezone.utc))
    )
    return result.rowcount


def cut_success(session, topic_id, ideas, dropped=0):
    """Тема разобрана: записать идеи и закрыть её — status=True.

    ideas — последовательность пар (suggestion, anchor) В ПОРЯДКЕ ОТВЕТА
    модели. num проставляется здесь, 1..N, чтобы нумерация была одна на весь
    проход, а не у каждого вызывающего своя.

    ПУСТОЙ СПИСОК — ЗАКОННЫЙ ИСХОД, А НЕ ПРОВАЛ. Ответ «НЕТ ИДЕЙ» значит, что
    тема разобрана и просьб в ней нет: строк ноль, status=True.

    DELETE ПЕРЕД ВСТАВКОЙ — не перестраховка. При перевыводе темы (сметатель
    вернул её в пул, проход второй раз) старые строки остались бы на месте, и
    вставка легла бы на uq_suggestions_topic_num. Удаление и вставка в одной
    транзакции: пустого промежутка снаружи не видно.

    Возвращает число записанных идей.
    """
    logger.debug("Called function")
    session.execute(delete(Suggestion).where(Suggestion.topic_id == topic_id))
    result = session.execute(
        select(Topic.created_at)
        .where(Topic.topic_id==topic_id))
    created_at = result.scalar()


    rows = [
        {"topic_id": topic_id, "num": num, "suggestion": suggestion, "anchor": anchor, 'last_checked_at': created_at}
        for num, (suggestion, anchor) in enumerate(ideas, start=1)
    ]
    if rows:
        session.execute(Suggestion.__table__.insert(), rows)

    session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_status=True, cut_fail_reason=None, cut_dropped_ideas=dropped)
    )
    return len(rows)


def cut_failed(session, topic_id, reason):
    """Тема забракована: снять застолбление и нарастить счётчик попыток.

    model и created_at обнуляются, поэтому тема сразу возвращается в пул и её
    подберёт тот же раннер — отдельный проход перевывода не нужен. Упирается
    она в constants.MAX_CUT_RETRIES внутри _FREE.

    Строки suggestions тут не трогаются намеренно. Провал бывает частичным
    (модель вернула часть идей и оборвалась), и стирать уже записанное решает
    вызывающий, а не сеттер статуса.

    Возвращает rowcount: 0 значит, что темы с таким id нет.
    """
    logger.debug("Called function")
    result = session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_status=False, cut_model=None, cut_started_at=None,
                cut_retries=Topic.cut_retries + 1, cut_fail_reason=reason)
    )
    return result.rowcount


def cut_oversized(session, topic_id):
    """Ответ не влез в потолок вывода: закрыть тему БЕЗ попыток.

    Отличается от cut_failed именно этим. Сеть и 429 повторить стоит — они про
    канал, а не про тему; MAX_TOKENS про саму тему, и повтор при temperature=0
    даёт тот же обрыв: у 131236 три повтора из трёх дали пустоту.

    Попытки сжигаются сразу (retries = MAX_CUT_RETRIES), потому что из пула тему
    выводит только _FREE, а он смотрит на retries и model. Зачем она выведена,
    видно по fail_reason, иначе такая тема была бы неотличима от сгоревшей
    честно за четыре провала.
    """
    logger.debug("Called function")
    result = session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_status=False, cut_model=None, cut_started_at=None,
                cut_retries=constants.MAX_CUT_RETRIES, cut_fail_reason="max_tokens")
    )
    return result.rowcount


def release_topic(session, topic_id):
    """Вернуть тему в пул: снять застолбление, статус не выставлять.

    retries сознательно НЕ трогается: освобождение — не отмена попытки.
    Сметатель возвращает тему в пул после зависшего запроса, и если бы он
    заодно обнулял счётчик, тема с битым текстом крутилась бы вечно.

    Идеи не удаляются: зависший запрос ничего не записал, а если тема
    возвращается после частичной записи — старые строки снимет DELETE
    в cut_success при следующем удачном проходе.
    """
    logger.debug("Called function")
    result = session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_model=None, cut_status=None, cut_started_at=None)
    )
    return result.rowcount


def get_unembedded(session, limit):
    logger.debug("Called function")
    stmt = (select(Suggestion.id, Suggestion.suggestion)
            .where(Suggestion.embedding.is_(None))
            .order_by(Suggestion.id)
            .limit(limit))
    return session.execute(stmt).all()


def set_embeddings(session, rows):
    logger.debug("Called function")
    session.execute(update(Suggestion), rows)
    return len(rows)


def get_suggestion_for_judge(session):
    logger.debug("Called function")
    stmt = (select(Suggestion.id, Suggestion.topic_id, Suggestion.suggestion)
            .where(*_JUDGE_FREE)
            .order_by(Suggestion.id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_judge_candidates(session, suggestion_id):
    logger.debug("Called function")
    stmt = (select(PatchNote.id, PatchNote.type, PatchNote.scope, PatchNote.proof,
                   PatchNote.patchnote, Update.published_at)
            .join(SuggestionCandidate, SuggestionCandidate.patchnote_id == PatchNote.id)
            .join(Update, Update.news_id == PatchNote.patchnote_topic_id)
            .where(SuggestionCandidate.suggestion_id == suggestion_id, *_PENDING_PAIR)
            .order_by(SuggestionCandidate.ce_score.desc(), PatchNote.id))
    return session.execute(stmt).all()


def update_suggestion_judge(session, suggestion_id, model):
    logger.debug("Called function")
    result = session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_model=model, judge_status=None, judge_created_at=datetime.now(timezone.utc))
    )
    return result.rowcount


def judge_success(session, suggestion_id, verdicts, missing=0):
    logger.debug("Called function")
    rows = [
        {"suggestion_id": suggestion_id, "patchnote_id": patchnote_id,
         "relation": relation, "scope": scope, "judge_expl": judge_expl}
        for patchnote_id, relation, scope, judge_expl in verdicts
    ]
    if rows:
        session.execute(SuggestionPatchnote.__table__.insert(), rows)

    session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_status=True,
                judge_retries=Suggestion.judge_retries + (1 if missing else 0),
                judge_fail_reason="missing_verdicts" if missing else None)
    )
    return len(rows)


def judge_failed(session, suggestion_id, reason):
    logger.debug("Called function")
    result = session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_status=False, judge_model=None, judge_created_at=None,
                judge_retries=Suggestion.judge_retries + 1, judge_fail_reason=reason)
    )
    return result.rowcount


def release_suggestion_judge(session, suggestion_id):
    logger.debug("Called function")
    result = session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_model=None, judge_status=None, judge_created_at=None)
    )
    return result.rowcount


def get_bugged_judges(session, timer):
    logger.debug("Called function")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = session.execute(
        select(Suggestion.id)
        .where(Suggestion.judge_status.is_not(True),
               Suggestion.judge_model.is_not(None),
               Suggestion.judge_created_at < cutoff)
        .order_by(Suggestion.id)
        .with_for_update(skip_locked=True)
    ).all()
    return rows

def get_suggestions_data(session, limit):
    result = session.execute(
        select(Suggestion.id, Suggestion.suggestion, Suggestion.embedding, Suggestion.last_checked_at)
        .where(Suggestion.embedding.is_not(None),
               Suggestion.last_checked_at < select(
                func.max(Update.published_at))
                .join(PatchNote, Update.news_id==PatchNote.patchnote_topic_id)
                .scalar_subquery())
        .limit(limit))

    return result.all()

def update_suggestions_check_time(session, ids):
    session.execute(
        update(Suggestion)
        .where(Suggestion.id.in_(ids))
        .values(last_checked_at=datetime.now(timezone.utc))
    )
