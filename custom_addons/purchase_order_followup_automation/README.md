# Vendor Purchase Order Follow-Up — Odoo 18 Community

## Features
- Scheduled follow-up for confirmed POs older than 30 days based on **approval/confirmation date**.
- Ignores cancelled, draft, locked/done, or fully received orders.
- One automatic follow-up per PO; manual **Send Vendor Follow-Up** button.
- PO Follow-Up Status: No Follow-Up Required, Follow-Up Pending, Follow-Up Email Sent, Vendor Replied, Closed.
- Stores sent and reply timestamps; outgoing template is associated with the PO.
- Uses Odoo native email threading, so properly routed replies appear in the PO chatter.
- Status updates to Vendor Replied for matching inbound emails from the vendor.

## Installation
1. Copy `purchase_order_followup_automation` to your Odoo 18 addons path.
2. Restart Odoo and Update Apps List.
3. Install **Purchase Order Follow-Up Automation**.
4. Set up a functioning outgoing email server and incoming email routing (catchall / reply-to, incoming mail server or forwarding) for your domain. Without incoming routing, replies cannot reach PO chatter.
5. Confirm vendor email addresses.
6. Purchase > Orders > Purchase Orders > open a PO. Check the Vendor Follow-Up section and test the button.
7. Enable developer mode; Settings > Technical > Automation > Scheduled Actions. Run **Purchase: Vendor Follow-Up After 30 Days** manually to test the automation (sends real emails).

## Scope / Important notes
- Only confirmed POs in standard `purchase` state with unreceived product quantities are eligible. '30 days' means 30 x 24 hours from `date_approve`.
- A service PO with no received quantities may be included until completed; adjust `_followup_is_open` to your policy.
- Vendor replies are matched by the Odoo incoming-mail gateway's Message-Id/References linkage and by email address. Replies from a different vendor contact address will appear in chatter if routed, but do not switch status unless you extend allowed senders.
- This module **does not change** Odoo's standard purchase order workflow state.
- Sending mail to an SMTP server is not a guarantee of ultimate inbox delivery.
- Status is set to Sent when the outgoing mail record reports `sent`; if sending fails, the cron leaves it pending to retry.
- Use a staging database and test the email reply chain before production.
