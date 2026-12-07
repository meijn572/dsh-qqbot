"""Optional one-shot invitation, armed by a foreground interaction."""


class Activity:
    def __init__(self, delay_seconds: float):
        self.delay_seconds = delay_seconds
        self.offered = False

    def offer(self) -> dict | None:
        if self.offered:
            return None
        self.offered = True
        return {
            "delaySeconds": self.delay_seconds,
            "prompt": (
                "You have an optional moment for a self-directed activity. "
                "You may simply finish without writing any user-facing text. "
                "Speak only if you independently have something useful to share."
            ),
        }
