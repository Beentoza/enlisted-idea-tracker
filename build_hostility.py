# -*- coding: utf-8 -*-
"""
Полный проход: скорим ВСЕ (не удалённые/скрытые) посты, пишем СЫРЬЁ в
таблицу post_hostility, поверх — VIEW v_hostility со срач-баллом.

Раскладка обязанностей:
  Python (тут)  -> сырые компоненты: challenge/condescend/dismiss/bang/
                   you_q_raw/mock_dev/n_chars. То, что SQL не умеет.
  VIEW (SQL)    -> срач-балл = формула НАД сырьём: крышка bang + гейт you_q.
                   Тюнится через CREATE OR REPLACE без пересканирования.
"""
import psycopg
from hostility_lexicon import score_post

DSN = "host=localhost port=5432 dbname=forum_statistic user=postgres password=postgres"
BATCH = 20000

DDL_TABLE = """
CREATE TABLE IF NOT EXISTS post_hostility (
    id              integer  PRIMARY KEY,
    author_id       integer,     -- внутренний users.id (канон схемы, FK posts.author_id)
    challenge       smallint NOT NULL,
    condescend      smallint NOT NULL,
    dismiss         smallint NOT NULL,
    bang            smallint NOT NULL,
    you_q_raw       boolean  NOT NULL,
    mock_dev        smallint NOT NULL,
    n_chars         integer  NOT NULL
);
"""

# срач-балл живёт ЗДЕСЬ, в VIEW — крутишь без рескана.
# ЯКОРЬ = лексика L = challenge+condescend+dismiss. Только слова из словаря
#   доказывают, что это срач. bang(?!) и you_q(«ты…?») — НЕ маркеры, а ДОБАВКА:
#   красят тон вверх ТОЛЬКО поверх реальной лексики (L>0), в одиночку балл не рожают.
# bang: крышка LEAST(bang,2) — рант на голых ?! не гонит балл.
# Раньше гейт смотрел (L+bang)>0, из-за чего голая пунктуация «ты…?!» лепила
#   балл 2-3 без единого словесного маркера (кейс myfffff) — теперь требуем L>0.
DDL_VIEW = """
CREATE OR REPLACE VIEW v_hostility AS
SELECT
    id,
    author_id,
    challenge, condescend, dismiss, bang, you_q_raw, mock_dev, n_chars,
    ( challenge + condescend + dismiss
      + CASE
          WHEN (challenge + condescend + dismiss) > 0
          THEN LEAST(bang, 2) ELSE 0
        END
      + CASE
          WHEN you_q_raw
           AND (challenge + condescend + dismiss) > 0
          THEN 1 ELSE 0
        END
    ) AS srach
FROM post_hostility;
"""

def main():
    read = psycopg.connect(DSN)
    write = psycopg.connect(DSN)

    with write.cursor() as wc:
        wc.execute(DDL_TABLE)
        wc.execute("TRUNCATE post_hostility;")
    write.commit()

    rc = read.cursor(name="posts_stream")   # серверный курсор, стримим
    rc.itersize = BATCH
    rc.execute("""
        SELECT id, author_id, text_clean
        FROM posts
        WHERE text_clean IS NOT NULL AND length(text_clean) > 0
          AND deleted_at IS NULL AND hidden IS NOT TRUE
    """)

    n = 0
    copy_sql = ("COPY post_hostility "
                "(id, author_id, challenge, condescend, dismiss, "
                "bang, you_q_raw, mock_dev, n_chars) FROM STDIN")
    with write.cursor() as wc, wc.copy(copy_sql) as cp:
        for post_id, author, text in rc:
            r = score_post(text)
            cp.write_row((post_id, author,
                          r["challenge"], r["condescend"], r["dismiss"],
                          r["bang"], r["you_q_raw"], r["mock_dev"], r["n_chars"]))
            n += 1
            if n % 100000 == 0:
                print(f"  ...{n} scored")
    write.commit()
    rc.close()

    with write.cursor() as wc:
        wc.execute(DDL_VIEW)
    write.commit()

    print(f"OK: {n} posts -> post_hostility, view v_hostility ready")
    read.close(); write.close()

if __name__ == "__main__":
    main()
