"""FSM-состояния бота (dict-based, без aiogram)."""

from enum import Enum, auto


class UserState(Enum):
    IDLE = auto()
    WAITING_FOR_TITLE = auto()
    WAITING_FOR_QUESTION = auto()


class FSMStorage:
    """Simple in-memory FSM storage keyed by user_id."""

    def __init__(self):
        self._states: dict[int, UserState] = {}
        self._data: dict[int, dict] = {}

    def get_state(self, user_id: int) -> UserState:
        return self._states.get(user_id, UserState.IDLE)

    def set_state(self, user_id: int, state: UserState) -> None:
        self._states[user_id] = state

    def get_data(self, user_id: int) -> dict:
        return self._data.get(user_id, {})

    def update_data(self, user_id: int, **kwargs) -> None:
        self._data.setdefault(user_id, {}).update(kwargs)

    def clear(self, user_id: int) -> None:
        self._states.pop(user_id, None)
        self._data.pop(user_id, None)


# Global singleton — used across handlers and callbacks
fsm = FSMStorage()
