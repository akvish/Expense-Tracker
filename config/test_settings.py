from .settings import *  # noqa: F401, F403

# Explicit in-memory database override for running unit tests when PostgreSQL is offline.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
