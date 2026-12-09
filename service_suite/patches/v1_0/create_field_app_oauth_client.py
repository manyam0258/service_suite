"""Create the OAuth client the Yathva Field app logs in with (Authorization Code + PKCE).

It is a public client: the app cannot keep a secret, so PKCE protects the
code exchange. skip_authorization is on because this is the company's own app.
"""

import frappe

CLIENT_ID = "yathva-field"
REDIRECT_URI = "in.yathva.field://oauth"


def execute():
	if not frappe.db.exists("OAuth Client", CLIENT_ID):
		client = frappe.get_doc(
			{
				"doctype": "OAuth Client",
				"app_name": "Yathva Field",
				"scopes": "all openid",
				"redirect_uris": REDIRECT_URI,
				"default_redirect_uri": REDIRECT_URI,
				"grant_type": "Authorization Code",
				"response_type": "Code",
				"skip_authorization": 1,
			}
		)
		client.insert(set_name=CLIENT_ID, ignore_permissions=True)

	frappe.db.set_single_value("Field App Settings", "oauth_client", CLIENT_ID)
