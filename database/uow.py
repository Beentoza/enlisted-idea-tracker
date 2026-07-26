# database/uow.py
# Единственный владелец транзакции — СИНХРОННЫЙ аналог Kaiji database/uow.py.
# Db-функции внутри делают только add/execute + raise, свой commit/rollback НЕ зовут.
# Одна UoW = одна сессия = одна транзакция → открываем её на страницу, а не на юзера,
# чтобы не плодить миллиард сессий.
from database.factory import SessionLocal


class UnitOfWork:
    def __enter__(self):
        self.session = SessionLocal()
        self.session.begin()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type:
                self.session.rollback()
            else:
                self.session.commit()
        finally:
            self.session.close()
