"""IVR State Machine — tracks call state across menu levels
and injects dynamic subscriber account context from TelcoStore."""

from typing import Optional
from services.telco_store import TelcoStore

IVR_TREE = {
    0: {
        "label": "main menu",
        "prompt": "Welcome to Telco Support. Say your issue, or press 1 for Account, 2 for Recharge, 3 for Network Support.",
        "keys": {"1": 1, "2": 2, "3": 3},
    },
    1: {
        "label": "account services",
        "prompt": "Account Services. Say what you need, or press 1 for Balance, 2 for Plan Details, 0 to go back.",
        "keys": {"1": 4, "2": 5, "0": 0, "*": 0},
    },
    2: {
        "label": "recharge",
        "prompt": "Recharge. Tell me the pack you want, like 199, 299, 499, or 799, or press 0 to go back.",
        "keys": {"0": 0, "*": 0},
    },
    3: {
        "label": "ai support",
        "prompt": "You are now connected to AI Support. Ask me anything about your account or network. Press 0 to go back to main menu.",
        "keys": {"0": 0, "*": 0},
    },
    4: {
        "label": "balance inquiry",
        "prompt": "Your current prepaid balance is 245.50 rupees, with 1.4 GB of high-speed data remaining today. Press star for Account Services, or 0 for Main Menu.",
        "keys": {"0": 0, "*": 1},
    },
    5: {
        "label": "plan details",
        "prompt": "You are on the 299 Unlimited 5G plan with 1.5 GB daily data and unlimited voice calls. Press star for Account Services, or 0 for Main Menu.",
        "keys": {"0": 0, "*": 1},
    },
}


class IVRStateMachine:
    """Manages IVR menu level and provides live context for each call session."""

    def __init__(self, store: Optional[TelcoStore] = None):
        self.level = 0
        self.history: list[int] = [0]
        self.store = store

    @property
    def label(self) -> str:
        return IVR_TREE.get(self.level, IVR_TREE[0])["label"]

    def _dynamic_prompt(self, level: int) -> str:
        node = IVR_TREE.get(level, IVR_TREE[0])
        if self.store is not None:
            acc = self.store.get_account()
            if acc:
                if level == 4:
                    return (
                        f"Your current prepaid balance is {acc['balance_inr']:.2f} rupees, "
                        f"with {acc['data_remaining_gb']} GB of high-speed data remaining today, "
                        f"valid until {acc['validity_date']}. "
                        "Press star for Account Services, or 0 for Main Menu."
                    )
                if level == 5:
                    return (
                        f"You are on the {acc['plan_name']} plan with {acc['data_remaining_gb']} GB "
                        f"high-speed data remaining today, valid until {acc['validity_date']}. "
                        "Press star for Account Services, or 0 for Main Menu."
                    )
        return node["prompt"]

    @property
    def context(self) -> str:
        node = IVR_TREE.get(self.level, IVR_TREE[0])
        return f"IVR Level: {self.level} ({node['label']}). {self._dynamic_prompt(self.level)}"

    def handle_dtmf(self, key: str) -> dict:
        """Handle a DTMF keypress. Returns state update dict."""
        node = IVR_TREE.get(self.level, IVR_TREE[0])
        next_level = node["keys"].get(key)

        if next_level is not None:
            self.level = next_level
            self.history.append(next_level)
            new_node = IVR_TREE[self.level]
            return {
                "changed": True,
                "level": self.level,
                "label": new_node["label"],
                "prompt": self._dynamic_prompt(self.level),
            }

        return {"changed": False, "level": self.level, "label": node["label"]}

    def reset(self) -> None:
        self.level = 0
        self.history = [0]
