"""Password hashing is slow on purpose. Tests that make many users don't need that."""
from packages.core import auth

auth.PASSWORD_ROUNDS = 2_000
