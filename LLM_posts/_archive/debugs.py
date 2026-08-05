import time
from database.db_functions import db_authormonth
from database.uow import UnitOfWork

def check_for_bugged_cells():
    while True:
        time.sleep(30*60) # каждые 30 минут
        with UnitOfWork() as uow:
            rows = db_authormonth.get_bugged_cells(session=uow.session, timer=120)
            for row in rows:
                db_authormonth.release_cell(uow.session, row.id)




if __name__ == "__main__":
    check_for_bugged_cells()