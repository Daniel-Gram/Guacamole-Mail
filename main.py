"""Guacamole Mail entry point.

The app follows Model–View–Controller:
  models/       data and rules (with SQL/ and mailFunctions/ for storage and the mail servers)
  views/        Qt widgets
  controllers/  connect the two
"""

from SQL.database import init_db
from controllers.app_controller import run


def main():
    init_db()
    run()


if __name__ == "__main__":
    main()
