"""PR-Foundry/framework#451: Wiki User is given through the caller's own User.

`add_wiki_user_role` ran on User after_insert and inserted the Has Role row in the DB
only. The caller's next save of the same object (portal sign_up's `add_roles`, ERPNext's
`set_default_role`) deleted it as a child the object did not know about, and the DB-only
row skipped every rule in User.validate (disabled roles, role profiles, user types).
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase


def _delete_probe_user(name: str, email: str) -> None:
	"""Remove a probe User and every row its creation made, including the Contact that
	User.on_update creates (User.on_trash only unlinks it)."""
	contacts = set(frappe.get_all("Contact", filters={"user": name}, pluck="name"))
	contacts.update(frappe.get_all("Contact Email", filters={"email_id": email}, pluck="parent"))
	if "drive" in frappe.get_installed_apps():
		frappe.db.delete("Drive Settings", {"user": ["in", [name, email]]})
	if frappe.db.exists("User", name):
		frappe.delete_doc("User", name, force=True, ignore_permissions=True)
	for contact in contacts:
		if frappe.db.exists("Contact", contact):
			frappe.delete_doc("Contact", contact, force=True, ignore_permissions=True)
	frappe.db.delete("Has Role", {"parent": name})
	frappe.db.commit()


def _new_probe_user(**fields):
	email = f"{frappe.generate_hash(length=8)}@example.test"
	return frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "Probe",
			"user_type": "Website User",
			"send_welcome_email": 0,
			**fields,
		}
	)


class TestWikiUserRoleOnNewUser(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.extra_role = f"Probe451 {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Role", "role_name": cls.extra_role, "desk_access": 0}).insert(
			ignore_permissions=True
		)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.db.delete("Has Role", {"role": cls.extra_role})
		frappe.delete_doc("Role", cls.extra_role, force=True, ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def test_add_roles_after_insert_keeps_wiki_user(self):
		user = _new_probe_user()
		try:
			user.insert(ignore_permissions=True)
			user.add_roles(self.extra_role)

			roles = frappe.get_roles(user.name)
			self.assertIn("Wiki User", roles)
			self.assertIn(self.extra_role, roles)
			if "drive" in frappe.get_installed_apps():
				self.assertIn("Drive User", roles)  # another app's hook role survives too
			self.assertIn("Wiki User", {r.role for r in user.roles})
			self.assertEqual(frappe.db.count("Has Role", {"parent": user.name, "role": "Wiki User"}), 1)
		finally:
			_delete_probe_user(user.name, user.email)

	def test_disabled_wiki_user_role_is_not_granted(self):
		# Patch the reader in-process: writing Role.disabled would change the shared site's
		# state for every concurrent test (Role.validate on disable also strips the role
		# from every user). User.remove_disabled_roles reads through frappe.get_all.
		real_get_all = frappe.get_all

		def get_all(doctype, *args, **kwargs):
			if doctype == "Role" and kwargs.get("filters") == {"disabled": 1}:
				return [frappe._dict(name="Wiki User")]
			return real_get_all(doctype, *args, **kwargs)

		user = _new_probe_user()
		try:
			with patch.object(frappe, "get_all", get_all):
				user.insert(ignore_permissions=True)

			self.assertNotIn("Wiki User", frappe.get_roles(user.name))
			self.assertFalse(frappe.db.exists("Has Role", {"parent": user.name, "role": "Wiki User"}))
		finally:
			_delete_probe_user(user.name, user.email)

	def test_role_profile_without_wiki_user_is_respected(self):
		profile = frappe.get_doc(
			{
				"doctype": "Role Profile",
				"role_profile": f"Probe451 {frappe.generate_hash(length=6)}",
				"roles": [{"role": self.extra_role}],
			}
		).insert(ignore_permissions=True)
		user = _new_probe_user(role_profiles=[{"role_profile": profile.name}])
		try:
			user.insert(ignore_permissions=True)

			roles = frappe.get_roles(user.name)
			self.assertIn(self.extra_role, roles)
			self.assertNotIn("Wiki User", roles)
		finally:
			_delete_probe_user(user.name, user.email)
			frappe.delete_doc("Role Profile", profile.name, force=True, ignore_permissions=True)
			frappe.db.commit()
