from sqlalchemy import (
    Column, Integer, SmallInteger, ForeignKey, ForeignKeyConstraint, Index
)

from database.factory import Base


class ThemeSource(Base):
    """Из каких тем частей склеена тема месяца. Заполняет REDUCE, не лист.

    Создаётся пустой и остаётся пустой до reduce-прохода — планировщик частей
    в неё не пишет.

    PK (part_id, part_theme_id) — это не аккуратность, а инвариант «один ключ
    части уходит максимум в одну тему месяца». Гемма нарушила его 6 раз на
    14 ячейках (_reduce_2026-07-31.md §4), поэтому держит его СУБД.
    FK на author_part.id убивает выдуманный моделью ключ прямо на вставке.

    FK СОСТАВНОЙ — (part_id, author_month_id) -> author_part (id, author_month_id).
    Одноколоночный проверял бы только существование части, и строку, где часть
    от одной ячейки, а author_month_id от другой, СУБД пропустила бы. Ради того,
    чтобы этого не могло быть, таблица и выбиралась вместо JSONB.

    Одноколоночный `fk_theme_source_part` составным НАКРЫТ полностью
    (author_month_id объявлен NOT NULL, дыры MATCH SIMPLE тут нет) и оставлен
    намеренно, а не по недосмотру: он даёт понятную ошибку на выдуманном
    part_id и страхует от снятия составного чужой рукой. Две проверки на
    вставку при ~50 тыс. строк за весь проект — не цена. Не «прибирать».

    Строки "W1T3" в БД не хранятся: разбор W<no>T<id> -> (part_id, part_theme_id)
    делает валидатор при записи.
    """

    __tablename__ = "theme_source"

    # отдельного FK на author_month тут нет: составной ниже его накрывает
    author_month_id = Column(Integer, nullable=False)
    cell_theme_id = Column(SmallInteger, nullable=False)   # id внутри author_month.themes, 1..8
    part_id = Column(Integer, ForeignKey("author_part.id", name="fk_theme_source_part"),
                     nullable=False, primary_key=True)
    part_theme_id = Column(SmallInteger, nullable=False, primary_key=True)  # id внутри author_part.themes

    __table_args__ = (
        ForeignKeyConstraint(
            ["part_id", "author_month_id"],
            ["author_part.id", "author_part.author_month_id"],
            name="fk_theme_source_part_month",
        ),
        Index("ix_theme_source_cell_theme", "author_month_id", "cell_theme_id"),
    )
