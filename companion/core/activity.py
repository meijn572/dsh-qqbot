"""Optional one-shot invitation, armed by a foreground interaction."""


from execution import Module, Run


class Activity(Module):
    def __init__(self, delay_seconds: float):
        self.delay_seconds = delay_seconds
        self.offered = False

    def on_dialogue_completed(self) -> Run | None:
        if self.offered:
            return None
        self.offered = True
        return Run(
            "followup",
            (
                "You have an optional moment for a self-directed activity. "
                "You may simply finish without writing any user-facing text. "
                "Speak only if you independently have something useful to share."
            ),
            delay_seconds=self.delay_seconds,
        )
