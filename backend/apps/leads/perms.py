"""Lead permission codes. Declared on Lead.Meta.permissions (default_permissions is empty).

Source visibility (approved C-1) is ONLY `view_lead_source`: Digital Marketing Executive and
Admin. A Relationship Manager or HR user must never hold it (a test pins the role grants)."""

CREATE_LEAD = "leads.create_lead"
EDIT_LEAD_DETAILS = "leads.edit_lead_details"
OVERRIDE_DUPLICATE = "leads.override_duplicate"
ASSIGN_LEAD = "leads.assign_lead"
DECIDE_CLOSURE = "leads.decide_closure"  # reserved for the Not Interested slice (S6)
VIEW_ALL_LEADS = "leads.view_all_leads"
VIEW_LEAD_SOURCE = "leads.view_lead_source"
WORK_OWN_LEADS = "leads.work_own_leads"
IMPORT_LEADS = "leads.import_leads"  # DME: bulk import (preview, then all-or-nothing commit)
