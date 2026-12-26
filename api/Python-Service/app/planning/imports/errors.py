"""What stops an import. Without other imports, because the parsing process loads it too."""


class UnreadableRoadmap(ValueError):
    """The file cannot be imported; the message says what to do and holds nothing from the file."""
