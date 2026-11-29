import requests

from desk_dictation.providers import TranscriptionError


class OpenAICompatibleProvider:
	"""Any server with POST {url}/audio/transcriptions: our local one, OpenAI, Groq, vLLM."""

	def __init__(self, config):
		self.config = config

	def transcribe(self, audio: bytes, content_type: str) -> str:
		config = self.config
		if not config.url:
			raise TranscriptionError("No speech server is set. Check Dictation Settings.")
		data = {"model": config.model, "response_format": "json"}
		if config.language:
			data["language"] = config.language
		if config.vocabulary:
			# Tested on large-v3: a sentence steers it, a bare list of names does not.
			data["prompt"] = f"Glossary: {config.vocabulary.strip().rstrip('.')}."
		headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
		extension = {"audio/mp4": "mp4", "audio/ogg": "ogg", "audio/wav": "wav"}.get(content_type, "webm")
		try:
			response = requests.post(
				config.url.rstrip("/") + "/audio/transcriptions",
				data=data,
				files={"file": (f"audio.{extension}", audio, content_type)},
				headers=headers,
				timeout=(5, config.timeout),
				allow_redirects=False,
			)
		except requests.Timeout:
			raise TranscriptionError("The speech server took too long.") from None
		except requests.RequestException:
			raise TranscriptionError("The speech server cannot be reached.") from None
		if response.status_code == 503:
			raise TranscriptionError("The speech server is busy or still starting. Try again shortly.")
		if response.status_code in (413, 415, 422) or (response.status_code == 400 and "audio" in response.text[:500]):
			raise TranscriptionError("The speech server could not read this recording.", unreadable=True)
		if response.status_code != 200:
			raise TranscriptionError(f"The speech server returned an error ({response.status_code}).")
		try:
			text = response.json()["text"]
		except (ValueError, KeyError, TypeError):
			raise TranscriptionError("The speech server sent an unexpected reply.") from None
		return str(text).strip()
