r"""Print a bcrypt hash for ADMIN_PASSWORD_HASH.

The password is read with getpass, so it never appears on screen, in the shell
history, or in a scrollback someone could later read over your shoulder. Only the
hash is printed - that is the value that goes into .env, and it cannot be reversed.

Run from the project root:
    .\.venv\Scripts\python.exe deploy\make_admin_hash.py
"""

import getpass
import sys

import bcrypt

password = getpass.getpass("новый пароль админки: ")
if password != getpass.getpass("ещё раз, для проверки: "):
    sys.exit("не совпали, ничего не сделано")
if len(password) < 10:
    sys.exit("меньше 10 символов - это пароль к админке, открытой в интернет")

# cost 12 matches the existing hash in .env; bcrypt only looks at the first 72
# bytes of the password, which is far more than anyone types
print()
print(bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode())
