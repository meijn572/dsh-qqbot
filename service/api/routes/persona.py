"""人格路由逻辑：读写。"""
from __future__ import annotations


def get_persona(store) -> dict:
    return store.get_persona()


def set_persona(store, lock, body: dict) -> dict:
    """设置页保存。两半都能写；没传的字段保持原值。

    关系两节不在这里 —— 它们住在 relationship 表，由关系复盘和
    /relationship/append 写。
    """
    constitution = body.get("constitution")
    self_model = body.get("self_model")
    if constitution is None and self_model is None:
        raise ValueError("constitution/self_model both empty")
    with lock:
        return store.set_persona(
            constitution=None if constitution is None else str(constitution),
            self_model=None if self_model is None else str(self_model),
        )
