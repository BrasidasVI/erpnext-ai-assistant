class FakeProvider:
	"""Returns fixed text. For tests and CI."""

	def __init__(self, config):
		self.config = config

	def transcribe(self, audio: bytes, content_type: str) -> str:
		return f"Fake transcript of {len(audio)} bytes."
