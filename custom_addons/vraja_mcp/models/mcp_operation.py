import json
import logging

import requests

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class McpAiOperation(models.Model):
    _name = "mcp.operation"
    _description = "MCP AI Operation"
    _order = "id desc"

    model_id = fields.Many2one(
        "mcp.enabled.model",
        string="Model",
        required=True,
        ondelete="cascade",
        help="Odoo model the instruction below applies to.",
    )
    operation = fields.Selection(
        [
            ("read", "Read"),
            ("create", "Create"),
            ("write", "Update"),
            ("unlink", "Delete"),
        ],
        string="Operation",
        required=True,
    )
    ai_agent_id = fields.Many2one(
        'ai.agent', string='AI Agent',
        help='The Odoo AI Agent whose configured LLM Model will be used for this analysis.',
    )
    ai_prompt = fields.Text(string="Instruction", required=True)
    response = fields.Text(string="AI Response", readonly=True, copy=False)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("running", "Running"),
            ("done", "Done"),
            ("failed", "Failed"),
        ],
        string="Status",
        default="draft",
        copy=False,
    )

    def action_run_ai_operation(self):
        self.ensure_one()
        self.write({"state": "running", "response": False})

        ICP = self.env['ir.config_parameter'].sudo()
        openai_api_key = ICP.get_param('ai.openai_key')


        # mcp_api_key = ICP.get_param("mcp_ai_operations.mcp_api_key")
        mcp_api_key = "2320aea34607826224ebd4b814c6a02808dabd3c"
        if not openai_api_key or not mcp_api_key:

            raise UserError(
                _(
                    "Set the OpenAI API Key and the MCP API Key in "
                    "Settings > General Settings > MCP AI Operations first."
                )
            )

        base_url = ICP.get_param("web.base.url")
        mcp_endpoint = f"{base_url}/mcp"

        prompt = (
            f"Odoo model: {self.model_id.display_name}\n"
            f"Requested operation: {self.operation}\n"  
            f"Instruction: {self.ai_prompt}"
        )

        payload = {
            "model": self.ai_agent_id.llm_model,
            "input": prompt,
            "tools": [
                {
                    "type": "mcp",
                    "server_label": "odoo_mcp",
                    "server_url": mcp_endpoint,
                    "headers": {"Authorization": f"Bearer {mcp_api_key}"},
                    "require_approval": "never",
                }
            ],
        }

        try:
            resp = requests.post(
                OPENAI_RESPONSES_URL,
                headers={
                    "Authorization": f"Bearer {openai_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=120,
            )
            resp.raise_for_status()
        except requests.RequestException as e:
            _logger.error("OpenAI Responses API call failed: %s", e)
            self.state = "failed"
            raise UserError(_("OpenAI API call failed: %s") % e)

        self.response = self._extract_output_text(resp.json())
        self.state = "done"

    def action_reset_to_draft(self):
        self.write({"state": "draft", "response": False})

    @staticmethod
    def _extract_output_text(data):
        if data.get("output_text"):
            return data["output_text"]
        texts = []
        for item in data.get("output", []):
            if item.get("type") == "message":
                for content in item.get("content", []):
                    if content.get("type") in ("output_text", "text"):
                        texts.append(content.get("text", ""))
        return "\n".join(texts) or json.dumps(data)