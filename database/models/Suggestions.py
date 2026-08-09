from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, Boolean,
    ForeignKey, UniqueConstraint, text
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.factory import Base


class Suggestion(Base):
    """Одна идея, вырезанная LLM из темы раздела предложений (шаг 6 «архитектора»).

    Единица работы модели — ТЕМА, единица хранения — ИДЕЯ: одна тема даёт
    от нуля до N строк. Тема без просьб («НЕТ ИДЕЙ») строк не оставляет вовсе,
    поэтому «тема не разобрана» и «тема разобрана, идей нет» по одной этой
    таблице не различаются — признак разбора живёт на стороне темы, не тут.

    У предложений своей структуры нет (`<li>` только у 19% тем), поэтому нарезка
    и есть полноценный запрос к модели, а не split по строкам.
    """

    __tablename__ = "suggestions"

    id = Column(Integer, primary_key=True)

    # FK на topics.topic_id, а НЕ на topics.id — такой колонки нет: первичный ключ
    # topics это форумный id темы от Discourse (data['id']), BigInteger, не
    # автоинкремент. Тип обязан совпадать, иначе FK не создастся.
    topic_id = Column(BigInteger, ForeignKey("topics.topic_id", name="fk_suggestions_topic"),
                      nullable=False)

    # Порядковый номер идеи ВНУТРИ темы, 1..N. Нужен, чтобы идею можно было
    # назвать устойчивым ключом (topic_id, num) в отчётах и перевыводах:
    # суррогатный id при перенарезке темы поедет, пара — нет.
    num = Column(SmallInteger, nullable=False)

    # Формулировка идеи как строки патчноута: что меняется и у какого объекта.
    # Всё конкретное (числа, названия моделей, нация) должно быть ЗДЕСЬ —
    # anchor дальше по пайплайну не идёт и сослаться на него нельзя.
    suggestion = Column(Text, nullable=False)

    # Строки патчнота, которые эта идея закрывает. Массив, а не одно значение:
    # идею внедряли кусками в разных патчах, поэтому шаг 8 держит ВСЕХ
    # кандидатов в пороге, а не «ближайшего победителя».
    # FK нет намеренно: таблицы правок ещё не существует, корпус лежит в
    # architect_probe/patch_corpus.json. Когда правки переедут в базу — вешать FK
    # отдельной ревизией.
    patchnote_ids = Column(ARRAY(Integer), nullable=True)

    # Цитата из темы, 3-10 слов дословно. ЯКОРЬ ДЛЯ ПРОВЕРКИ, не часть выдачи:
    # по нему видно, что модель не выдумала идею, а взяла из текста. Сверять
    # по первым 5 словам — треть «битых» цитат у локалки это верно найденное
    # место с вольно пересказанным хвостом.
    # nullable: Gemma умеет вернуть плейсхолдер вместо цитаты, такую строку
    # держим с NULL, а не выбрасываем.
    anchor = Column(Text, nullable=True)

    status = Column(Boolean, nullable=True)
    # NOT NULL DEFAULT 0, как у author_part: отбор на перевывод идёт предикатом
    # retries = 0, и NULL молча выкинул бы строку из отбора.
    retries = Column(SmallInteger, nullable=False, server_default=text("0"))

    __table_args__ = (
        # уникальность пары + индекс под поиск идей темы одним объектом:
        # topic_id стоит первым, поэтому отдельный индекс по нему не нужен.
        UniqueConstraint("topic_id", "num", name="uq_suggestions_topic_num"),
    )
