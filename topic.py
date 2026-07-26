import requests
import time
from helpers.logger import internal_logger as logger
from helpers.dates import parse_forum_ts
from helpers.post_parse import clean_cooked, extract_like_count
from database.uow import UnitOfWork
from database.db_functions.db_topic import add_topic
from database.db_functions.db_post import add_post
from database.db_functions.db_user import add_users_bulk
from database.models.Topics import TopicStatus
from main import get, minimal_timesleep


TOPICS_PAGE_LIST = 30
path = get(f'/about.json')

topic_count = path['about']['stats']['topic_count']
posts_count = path['about']['stats']['post_count']
user_count = path['about']['stats']['user_count']
topic_cycles = (topic_count+29) // TOPICS_PAGE_LIST

def topic_searching(start_page=0):
    logger.info(f'Started work from page {start_page}')
    for topic_page in range(start_page, topic_cycles+1):
        logger.success(f"Reading topic page {topic_page}")
        time.sleep(minimal_timesleep)
        topic_list = read_topic_page(topic_page)
        topics_page_list = min(len(topic_list['topic_list']['topics']), 30)
        for topic_num in range(topics_page_list):
            try:
                with UnitOfWork() as uow:
                    authors = {}   # distinct-авторы темы → один bulk-upsert перед commit
                    topic_slug, topic_id, cycles = read_topic_head(uow.session, topic_list, topic_num, authors)

                    if cycles > 1:
                        for topic_messages_page in range(2, cycles+1):
                            logger.debug(f"Intopic page {topic_messages_page}")
                            time.sleep(minimal_timesleep)
                            read_topic_messages(uow.session, topic_slug, topic_id, topic_messages_page, authors)

                    # авторы темы — одним multi-row INSERT ... ON CONFLICT перед commit
                    add_users_bulk(uow.session, authors)
            except Exception as e:
                logger.error(f"Topic #{topic_num} on page {topic_page} failed, skipping: {e}")
                continue

def read_topic_page(topic_page):
    result = get(f'/latest.json?page={topic_page}')
    return  result


def _collect_author(p, authors):
    """Складывает автора поста в аккумулятор {user_id: {поля}} — батч-апсерт в
    users сделает topic_searching в конце UoW (add_users_bulk), а не execute на
    каждого. Роли/группа/титул/trust/игровые id есть ТОЛЬКО в пейлоаде поста.
    Повтор автора просто перезаписывает словарь (значения те же). Набор ключей
    фиксирован под add_users_bulk.
    """
    uid = p.get('user_id')
    if uid is None:
        return
    custom = p.get('user_custom_fields') or {}
    gaijin = custom.get('gaijin_id')
    pixel = custom.get('PixelStorm_id')
    authors[uid] = {
        "username": p.get('username'),
        "avatar_template": p.get('avatar_template'),
        "moderator": p.get('moderator'),
        "admin": p.get('admin'),
        "staff": p.get('staff'),
        "primary_group_name": p.get('primary_group_name'),
        "user_title": p.get('user_title'),
        "trust_level": p.get('trust_level'),
        "gaijin_id": str(gaijin) if gaijin is not None else None,
        "pixelstorm_id": str(pixel) if pixel is not None else None,
    }


def save_posts(session, posts, authors):
    """Пишет post_stream['posts'] через add_post и КОПИТ авторов в аккумулятор
    `authors` (батч-апсерт в users — в конце UoW). author_id/reply_to_id тут НЕ
    резолвим — это отдельные проходы resolve_post_authors / resolve_post_replies.
    """
    for p in posts:
        _collect_author(p, authors)
        text_clean, quoted_users = clean_cooked(p.get('cooked'))
        add_post(
            session,
            forum_post_id=p['id'],
            topic_id=p['topic_id'],
            post_number=p.get('post_number'),
            author_user_id=p.get('user_id'),
            reply_to_post_number=p.get('reply_to_post_number'),
            cooked=p.get('cooked'),
            text_clean=text_clean,
            quoted_users=quoted_users,
            created_at=parse_forum_ts(p.get('created_at')),
            updated_at=parse_forum_ts(p.get('updated_at')),
            like_count=extract_like_count(p.get('actions_summary')),
            reply_count=p.get('reply_count'),
            quote_count=p.get('quote_count'),
            reads=p.get('reads'),
            score=p.get('score'),
            incoming_link_count=p.get('incoming_link_count'),
            version=p.get('version'),
            edit_reason=p.get('edit_reason'),
            post_type=p.get('post_type'),
            user_deleted=p.get('user_deleted'),
        )

def read_topic_head(session, topic_list, topic_num, authors):
    topic_slug = topic_list['topic_list']['topics'][topic_num]['slug']
    topic_id = topic_list['topic_list']['topics'][topic_num]['id']
    topic = get(f'/t/{topic_slug}/{topic_id}.json')
    logger.info(f"Reading topic id {topic_id}: {topic_slug}, posts {topic['posts_count']}, created at {topic['created_at'][:10]}, last posted at {topic['last_posted_at'][:10]}")
    logger.debug('Intopic page 1')

    # --- сохраняем тему в БД ---------------------------------------------
    # Пишем ФОРУМНЫЙ author_user_id (topic['user_id']) сразу, «бесплатно».
    # Внутренний author_id проставит resolve_topic_authors отдельным проходом
    # после того, как события и юзеры залиты.
    add_topic(
        session,
        topic_id=topic['id'],
        author_user_id=topic.get('user_id'),
        title=topic.get('title'),
        slug=topic.get('slug'),
        category_id=topic.get('category_id'),
        tags=topic.get('tags'),
        created_at=parse_forum_ts(topic.get('created_at')),
        last_posted_at=parse_forum_ts(topic.get('last_posted_at')),
        posts_count=topic.get('posts_count'),
        reply_count=topic.get('reply_count'),
        highest_post_number=topic.get('highest_post_number'),
        like_count=topic.get('like_count'),
        views=topic.get('views'),
        participant_count=topic.get('participant_count'),
        word_count=topic.get('word_count'),
        status=TopicStatus.from_flags(topic.get('closed'), topic.get('archived')),
        unlisted=(topic.get('visible') is False),   # visible=False → скрыт из списков
        pinned_at=parse_forum_ts(topic.get('pinned_at')),
    )

    # посты страницы 1 темы (post_stream['posts']) — в ту же session
    save_posts(session, topic['post_stream'].get('posts', []), authors)

    # getting len of posts to determine which answers should be
    messages_len = len(topic['post_stream']['stream'])
    cycles = (messages_len+19) // 20
    return topic_slug, topic_id, cycles



def read_topic_messages(session, topic_slug: str, topic_id: int, page: int, authors):
    """Reading messages inside of topic, adding every message"""
    try:
        data = get(f"/t/{topic_slug}/{topic_id}.json?page={page}")
        save_posts(session, data['post_stream'].get('posts', []), authors)
    except Exception as e:
        logger.error(f"read_topic_messages topic {topic_id} page {page}: {e}")






# if __name__ == "__main__":
#     # Спрашиваем стартовую страницу при запуске: ввёл 263 → поехал с 263.
#     # Пусто (просто Enter) → с нуля. Всего страниц: см. topic_cycles.
#     raw = input(f"С какой страницы начать? (0..{topic_cycles}, Enter = 0): ").strip()
#     start = int(raw) if raw else 0
#     topic_searching(start)
