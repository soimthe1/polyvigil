from shared.db import get_session_factory


def get_db():
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
