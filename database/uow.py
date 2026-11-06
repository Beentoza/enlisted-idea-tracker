# The single owner of the transaction.
# Db functions called inside it only add/execute and raise; they never commit or roll back.
# One UoW = one session = one transaction, so open it per page, not per user,
# to avoid creating a huge number of sessions.

class UnitOfWork:
    def __init__(self, factory):
        self.factory = factory
    def __enter__(self):
        self.session = self.factory()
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
