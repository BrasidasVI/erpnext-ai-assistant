import io
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase
from werkzeug.datastructures import FileStorage

from desk_dictation import api
from desk_dictation.providers import SpeechConfig, TranscriptionError, get_provider


class Request:
	def __init__(self, audio=b"abc", content_type="audio/webm;codecs=opus"):
		self.files = {"audio": FileStorage(io.BytesIO(audio), "a.webm", content_type=content_type)}


class Reply:
	def __init__(self, status=200, body=None):
		self.status_code, self.body, self.text = status, body, ""

	def json(self):
		if self.body is None:
			raise ValueError
		return self.body


class TestDictation(IntegrationTestCase):
	def setUp(self):
		for email in ("dd-one@example.com", "dd-two@example.com"):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Test", "send_welcome_email": 0})
				user.append("roles", {"role": "Sales User"})
				user.insert()
		frappe.db.set_single_value("Dictation Settings", "provider", "Fake")
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.request = None

	def test_send_is_idempotent_and_private(self):
		frappe.set_user("dd-one@example.com")
		first = api.send("id-1", "  hello ", "/desk/lead")
		self.assertEqual(first, api.send("id-1", "hello"))
		doc = frappe.get_doc("Dictation", first["name"])
		self.assertEqual((doc.text, doc.status), ("hello", "Sent"))
		self.assertTrue(doc.has_permission("read"))
		frappe.set_user("dd-two@example.com")
		self.assertFalse(frappe.get_doc("Dictation", first["name"]).has_permission("read"))
		self.assertEqual(frappe.get_list("Dictation"), [])

	def test_empty_text_and_guests_are_refused(self):
		self.assertRaises(frappe.ValidationError, api.send, "id-2", "   ")
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, api.send, "id-3", "hello")
		self.assertRaises(frappe.PermissionError, api.transcribe)

	# The endpoint ends its transaction, which would undo the users made in setUp.
	@patch.object(frappe.db, "rollback")
	def test_transcribe(self, _rollback):
		frappe.set_user("dd-one@example.com")
		frappe.local.request = Request()
		self.assertEqual(api.transcribe(), {"text": "Fake transcript of 3 bytes."})
		for bad in (Request(b""), Request(content_type="text/html")):
			frappe.local.request = bad
			self.assertRaises(frappe.ValidationError, api.transcribe)
		with patch.object(api, "MAX_AUDIO_BYTES", 2):
			frappe.local.request = Request()
			self.assertRaises(frappe.ValidationError, api.transcribe)

	def test_openai_compatible_provider(self):
		config = SpeechConfig("http://x/v1/", "m", "secret", "en", "Ladderly")
		provider = get_provider("OpenAI-compatible", config)
		with patch.object(requests, "post", return_value=Reply(body={"text": " hi "})) as post:
			self.assertEqual(provider.transcribe(b"a", "audio/webm"), "hi")
		self.assertEqual(post.call_args.args[0], "http://x/v1/audio/transcriptions")
		self.assertEqual(
			post.call_args.kwargs["data"],
			{"model": "m", "response_format": "json", "language": "en", "prompt": "Glossary: Ladderly."},
		)
		self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer secret"})
		for reply in (Reply(500), Reply(503), Reply(200), Reply(200, {"no": 1})):
			with patch.object(requests, "post", return_value=reply):
				self.assertRaises(TranscriptionError, provider.transcribe, b"a", "audio/webm")
		for error in (requests.Timeout, requests.ConnectionError):
			with patch.object(requests, "post", side_effect=error):
				self.assertRaises(TranscriptionError, provider.transcribe, b"a", "audio/webm")

	def test_unknown_provider(self):
		self.assertRaises(TranscriptionError, get_provider, "nope", SpeechConfig())
