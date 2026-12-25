class OutputWindow:
    """Collects streamed answer text and hands out the pieces each check should read.

    A check reads the new text plus a short overlap taken from the text before it,
    so a phrase that falls across the edge of two checks is still seen whole.
    """

    def __init__(self, window_chars: int, overlap_chars: int) -> None:
        self.window_chars = window_chars
        self.overlap_chars = overlap_chars
        self.text = ""
        self.checked_up_to = 0

    def add(self, delta: str) -> None:
        self.text += delta

    def take_full_window(self) -> str | None:
        if len(self.text) - self.checked_up_to < self.window_chars:
            return None
        return self._take_unchecked_text()

    def take_tail(self) -> str | None:
        if len(self.text) == self.checked_up_to:
            return None
        return self._take_unchecked_text()

    def _take_unchecked_text(self) -> str:
        start = max(0, self.checked_up_to - self.overlap_chars)
        piece = self.text[start:]
        self.checked_up_to = len(self.text)
        return piece
