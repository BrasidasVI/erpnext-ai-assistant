import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api
from desk_dictation.agent import models, queue

USER = "dd-models@example.com"
OTHER = "dd-models-other@example.com"
OFFER = {
	"provider": "claude", "model": "b", "effort": "medium",
	"models": [{"id": "a", "label": "A", "note": ""}, {"id": "b", "label": "B"}],
	"efforts": [{"id": "low", "label": "Low"}, {"id": "medium", "label": "Medium"}],
}


class TestModels(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (USER, OTHER):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Models", "send_welcome_email": 0})
				user.insert()
				user.add_roles("Sales User")
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32)})
		settings.save()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		models.heard_from(json.dumps(OFFER))
		frappe.set_user(USER)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.cache.delete_value(models.OFFER)

	def claimed(self, user):
		frappe.set_user(user)
		api.send(secrets.token_hex(8), "hello")
		frappe.set_user("Administrator")
		return queue._claim()

	def test_choice_is_per_user_and_reaches_the_runner(self):
		self.assertEqual((models.options()["model"], models.options()["effort"]), ("b", "medium"))
		models.choose("model", "a")
		self.assertEqual(models.choose("effort", "low")["model"], "a")
		job = self.claimed(USER)
		self.assertEqual((job["model"], job["effort"]), ("a", "low"))
		job = self.claimed(OTHER)
		self.assertEqual((job["model"], job["effort"]), ("b", "medium"))

	def test_only_what_is_offered(self):
		for field, value in (("model", "z"), ("effort", "max"), ("model", "--help"), ("owner", "a")):
			self.assertRaises(frappe.ValidationError, models.choose, field, value)
		models.choose("model", "a")
		# The choice is dropped when the runner no longer offers it, and kept apart for each provider.
		models.heard_from(json.dumps({**OFFER, "models": OFFER["models"][1:]}))
		self.assertEqual(models.options()["model"], "b")
		models.heard_from(json.dumps({**OFFER, "provider": "codex"}))
		self.assertEqual(models.options()["model"], "b")
		models.heard_from(json.dumps(OFFER))
		self.assertEqual(models.options()["model"], "a")

	def test_bad_offers_change_nothing(self):
		for bad in ("x", "[]", "{}", json.dumps({**OFFER, "models": 3}), json.dumps({**OFFER, "models": ["a"]})):
			models.heard_from(bad)
		self.assertEqual(len(models.options()["models"]), 2)

	def test_online(self):
		self.assertTrue(models.options()["online"])
		offer = models._offer()
		frappe.cache.set_value(models.OFFER, {**offer, "at": "2020-01-01 00:00:00"})
		self.assertFalse(models.options()["online"])
		frappe.cache.delete_value(models.OFFER)
		self.assertEqual((models.options()["online"], models.options()["models"]), (False, []))
		self.assertEqual(self.claimed(USER)["model"], "")
