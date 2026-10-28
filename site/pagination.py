from dataclasses import dataclass

from fastapi import Query


@dataclass(frozen=True)
class Pagination:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        """Return the num, from which page should start with (0-0, 1-20, 2-40) and e.t.c"""
        return (self.page - 1) * self.page_size


def get_pagination(
    page: int = Query(1, ge=1, description="Номер страницы, начиная с 1"),
    page_size: int = Query(20, ge=1, le=100, description="Размер страницы"),
) -> Pagination:
    """Read and validate page/page_size from the query string as a Pagination"""
    return Pagination(page=page, page_size=page_size)
