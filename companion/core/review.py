"""Prepare and apply recall notes from an immutable dialogue snapshot."""

from domains import Memory
from execution import Module, Reply, Run, Tool


class RecallReview(Module):
    def __init__(self, memory: Memory):
        self.memory = memory
        self.offered = False

    def tools(self) -> tuple[Tool, ...]:
        return (Tool(
            "companion_make_recall_note",
            "Ask Companion Core to form a short recall note from recent recorded dialogue.",
            {}, self.request,
        ),)

    def on_dialogue_completed(self) -> Run | None:
        if self.offered:
            return None
        self.offered = True
        return self.prepare()

    def request(self) -> Reply:
        task = self.prepare()
        if task is None:
            return Reply("No new dialogue snapshot needs a recall note.")
        return Reply("Recall note requested.", (task,))

    def prepare(self) -> Run | None:
        snapshot = self.memory.prepare_note()
        if snapshot is None:
            return None

        def complete(status: str, text: str | None) -> str:
            usable = text.strip() if status == "completed" and isinstance(text, str) else ""
            if not usable or len(usable) > 2000:
                self.memory.finish_note(snapshot["taskId"], None)
                return "The recall note was not saved."
            self.memory.finish_note(snapshot["taskId"], usable)
            return "Saved a recall note."

        return Run("internal", snapshot["prompt"], complete=complete)
