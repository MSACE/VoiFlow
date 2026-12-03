"""IVR State Machine — tracks call state across menu levels
and provides context to the LLM for structured navigation."""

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
        "prompt": "Recharge. Tell me the amount or plan you want, or press 0 to go back.",
        "keys": {"0": 0, "*": 0},
    },
    3: {
        "label": "ai support",
        "prompt": "You are now connected to AI Support. Ask me anything about your account or network. Press 0 to go back to main menu.",
        "keys": {"0": 0, "*": 0},
    },
    4: {
        "label": "balance inquiry",
        "prompt": "Your current prepaid balance is 245 rupees and 50 paise, with 1.4 GB of high-speed data remaining today. Press star for Account Services, or 0 for Main Menu.",
        "keys": {"0": 0, "*": 1},
    },
    5: {
        "label": "plan details",
        "prompt": "You are on the 299 Unlimited 5G plan with 1.5 GB daily data and unlimited voice calls, valid for 28 days. Press star for Account Services, or 0 for Main Menu.",
        "keys": {"0": 0, "*": 1},
    },
}


class IVRStateMachine:
    """Manages IVR menu level and provides context for each call session."""

    def __init__(self):
        self.level = 0
        self.history: list[int] = [0]

    @property
    def label(self) -> str:
        return IVR_TREE.get(self.level, IVR_TREE[0])["label"]

    @property
    def context(self) -> str:
        node = IVR_TREE.get(self.level, IVR_TREE[0])
        return f"IVR Level: {self.level} ({node['label']}). {node['prompt']}"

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
                "prompt": new_node["prompt"],
            }

        return {"changed": False, "level": self.level, "label": node["label"]}

    def reset(self):
        self.level = 0
        self.history = [0]
