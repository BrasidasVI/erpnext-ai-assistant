"""Speech-to-text providers. Each one turns audio into text; nothing else depends on which."""

from dataclasses import dataclass


class TranscriptionError(Exception):
	"""Message is safe to show to the user. Unreadable means that sending the same audio again will not help."""

	def __init__(self, message: str, unreadable: bool = False):
		super().__init__(message)
		self.unreadable = unreadable


@dataclass
class SpeechConfig:
	url: str = ""
	model: str = ""
	api_key: str = ""
	language: str = ""
	vocabulary: str = ""
	timeout: int = 100


def get_provider(name: str, config: SpeechConfig):
	from desk_dictation.providers.fake import FakeProvider
	from desk_dictation.providers.openai_compatible import OpenAICompatibleProvider

	providers = {"OpenAI-compatible": OpenAICompatibleProvider, "Fake": FakeProvider}
	if name not in providers:
		raise TranscriptionError("Unknown speech provider. Check Dictation Settings.")
	return providers[name](config)
