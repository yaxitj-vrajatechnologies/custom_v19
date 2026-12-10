# -*- coding: utf-8 -*-
"""
Client for the Packeta (Zasilkovna) REST/XML API and the pickup point / carrier JSON feeds.

Docs      : https://docs.packeta.com/docs/getting-started/packeta-api
API       : https://www.zasilkovna.cz/api/rest  (HTTP POST, XML body)
Feeds     : https://pickup-point.api.packeta.com/v5/<API_KEY>/<feed>/json

The root element of an API request is the method name, its children are the method
arguments. The response root is <response> with <status>ok|fault</status> and <result>.

This file deliberately has NO Odoo imports.
"""
import base64
import html
import logging
from xml.etree import ElementTree as ET

import requests

_logger = logging.getLogger(__name__)

PACKETA_REST_URL = "https://www.zasilkovna.cz/api/rest"
PACKETA_TRACKING_URL = "https://tracking.packeta.com/en/?id=%s"
PACKETA_FEED_URL = "https://pickup-point.api.packeta.com/v5/%s/%s/json"
PACKETA_FEED_LANGUAGES = ('en', 'cs', 'sk')

# Packeta packet status codes (https://docs.packeta.com/docs/packet-tracking/status-codes)
PACKETA_STATUS_HANDED_TO_CARRIER = 6
PACKETA_STATUS_DELIVERED = 7
PACKETA_STATUS_RETURNED = 10
PACKETA_STATUS_CANCELLED = 11
PACKETA_FINAL_STATUS_CODES = (PACKETA_STATUS_DELIVERED, PACKETA_STATUS_RETURNED, PACKETA_STATUS_CANCELLED)

PACKETA_STATUS_CODES = {
    1: "received data", 2: "arrived", 3: "prepared for departure", 4: "departed",
    5: "ready for pickup", 6: "handed to carrier", 7: "delivered", 9: "posted back",
    10: "returned", 11: "cancelled", 12: "collected", 14: "customs",
    15: "reverse packet arrived", 16: "delivery attempt", 17: "rejected by recipient",
    18: "rejected by recipient", 19: "return from hd no branch nearby", 20: "storage time expired",
    21: "packet cancelled but consigned", 22: "return overlimit", 23: "zbox delivery attempt",
    24: "zbox last delivery attempt", 25: "carrier first delivery attempt",
    26: "packet under investigation", 27: "packet investigation resolved",
    28: "favourite point redirect", 29: "no favourite point available redirect",
    30: "no favourite point set redirect", 31: "courier tracking code added",
    32: "on demand redirect", 33: "zbox pick up slot empty", 999: "unknown",
}


class PacketaError(Exception):
    """Raised for transport problems and for <status>fault</status> answers."""

    def __init__(self, message, fault=None, details=None):
        super(PacketaError, self).__init__(message)
        self.message = message
        self.fault = fault          # e.g. 'PacketAttributesFault', 'CancelNotAllowedFault'
        self.details = details or []

    def __str__(self):
        return self.message


def _strip_ns(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def element_to_python(el):
    """Generic XML -> dict/str converter (repeated tags become lists)."""
    if el is None:
        return None
    children = list(el)
    if not children:
        return (el.text or "").strip()
    out = {}
    for child in children:
        value = element_to_python(child)
        if child.tag in out:
            if not isinstance(out[child.tag], list):
                out[child.tag] = [out[child.tag]]
            out[child.tag].append(value)
        else:
            out[child.tag] = value
    return out


def as_list(value):
    """Packeta returns a dict for one record and a list for several."""
    if not value:
        return []
    return value if isinstance(value, list) else [value]


class PacketaClient(object):

    def __init__(self, api_password, url=None, timeout=90, log_callback=None):
        self.api_password = api_password or ""
        self.url = (url or PACKETA_REST_URL).strip()
        self.timeout = timeout
        self.log_callback = log_callback    # callable(text, label), e.g. delivery.carrier.log_xml

    # ------------------------------------------------------------------ #
    # XML helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _text(value):
        if isinstance(value, bool):
            return "1" if value else "0"
        return str(value)

    def _append(self, parent, tag, value):
        if value is None or value is False or value == "":
            return
        if isinstance(value, dict):
            node = ET.SubElement(parent, tag)
            for key, val in value.items():
                self._append(node, key, val)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self._append(parent, tag, item)
        else:
            ET.SubElement(parent, tag).text = self._text(value)

    def build_request(self, method, params=None, mask_password=False):
        root = ET.Element(method)
        ET.SubElement(root, "apiPassword").text = "********" if mask_password else self.api_password
        for key, value in (params or {}).items():
            self._append(root, key, value)
        return ET.tostring(root, encoding="utf-8")

    def _log(self, text, label):
        if self.log_callback:
            try:
                self.log_callback(text, label)
            except Exception:  # logging must never break a shipment
                _logger.exception("Packeta debug logging failed")

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #
    def _call(self, method, params=None, log_params=None):
        """POST the method and return the <result> element (or None for void methods).

        :param log_params: params written to the debug log instead of `params`
                           (used to keep base64 file contents out of the log).
        """
        body = self.build_request(method, params)
        self._log(self.build_request(method, log_params if log_params is not None else params,
                                     mask_password=True).decode("utf-8"), "packeta_request_%s" % method)
        try:
            response = requests.post(self.url, data=body, timeout=self.timeout,
                                     headers={"Content-Type": "text/xml; charset=utf-8"})
        except requests.exceptions.RequestException as exc:
            raise PacketaError("Could not reach the Packeta API: %s" % exc)

        if method not in ("packetLabelPdf", "packetsLabelsPdf", "packetCourierLabelPdf",
                          "packetsCourierLabelsPdf", "barcodePng"):
            self._log(response.text or "", "packeta_response_%s" % method)

        try:
            root = _strip_ns(ET.fromstring(response.content))
        except ET.ParseError:
            raise PacketaError("Unexpected answer from Packeta (HTTP %s): %s"
                               % (response.status_code, (response.text or "")[:300]))

        status = (root.findtext("status") or "").strip().lower()
        if status == "ok":
            return root.find("result")
        if status == "fault" or response.status_code != 200:
            raise self._build_fault(root)
        raise PacketaError("Unexpected Packeta response status '%s' (HTTP %s)" % (status, response.status_code))

    @staticmethod
    def _build_fault(root):
        """<fault>PacketAttributesFault</fault><string>...</string>
        <detail><attributes><fault><name>eshop_id</name><fault>message</fault></fault></attributes></detail>"""
        fault = (root.findtext("fault") or "").strip()
        message = (root.findtext("string") or "").strip()
        details = []
        detail = root.find("detail")
        if detail is not None:
            for node in detail.iter("fault"):
                name = (node.findtext("name") or "").strip()
                text = (node.findtext("fault") or "").strip()
                if name or text:
                    details.append("%s: %s" % (name, text) if name else text)
            if not details:
                raw = " ".join(t.strip() for t in detail.itertext() if t.strip())
                if raw:
                    details.append(raw)
        parts = [p for p in (fault, message) if p]
        text = ": ".join(parts) or "Unknown Packeta error"
        if details:
            text += "\n" + "\n".join(details)
        return PacketaError(text, fault=fault or None, details=details)

    @staticmethod
    def _decode_base64(result, what="label"):
        if result is None or not (result.text or "").strip():
            raise PacketaError("Packeta returned an empty %s." % what)
        return base64.b64decode(result.text.strip())

    @staticmethod
    def _unescape(result):
        """ZPL labels come HTML/XML escaped and must be unescaped before printing."""
        if result is None or not (result.text or "").strip():
            raise PacketaError("Packeta returned an empty ZPL label.")
        return html.unescape(result.text.strip())

    @staticmethod
    def _packet_id_detail(result):
        data = {
            "id": (result.findtext("id") or "").strip() if result is not None else "",
            "barcode": (result.findtext("barcode") or "").strip() if result is not None else "",
            "barcode_text": (result.findtext("barcodeText") or "").strip() if result is not None else "",
            "password": (result.findtext("password") or "").strip() if result is not None else "",
        }
        if not data["id"]:
            raise PacketaError("Packeta did not return a packet id.")
        return data

    # ------------------------------------------------------------------ #
    # Packet creation / cancel
    # ------------------------------------------------------------------ #
    def packet_attributes_valid(self, attributes):
        """Validate packet attributes WITHOUT creating a packet (safe pre-flight)."""
        self._call("packetAttributesValid", {"packetAttributes": attributes})
        return True

    def create_packet(self, attributes):
        return self._packet_id_detail(self._call("createPacket", {"packetAttributes": attributes}))

    def create_packet_claim_with_password(self, attributes):
        """Return packet (claim assistant). The result contains the consign password."""
        return self._packet_id_detail(
            self._call("createPacketClaimWithPassword", {"claimWithPasswordAttributes": attributes}))

    def cancel_packet(self, packet_id):
        """Only works while the packet was NOT physically handed over."""
        self._call("cancelPacket", {"packetId": packet_id})
        return True

    def create_storage_file(self, content, name):
        """Upload a customs document (invoice / EAD). `content` is the raw file content (bytes).
        Returns the storage file id used in the customs attributes invoiceFile / eadFile."""
        encoded = base64.b64encode(content).decode("ascii")
        result = self._call("createStorageFile",
                            {"storageFileAttributes": {"content": encoded, "name": name}},
                            log_params={"storageFileAttributes": {"content": "<base64 file>", "name": name}})
        file_id = ""
        if result is not None:
            node = result.find(".//id")
            file_id = ((node.text if node is not None else result.text) or "").strip()
        if not file_id:
            raise PacketaError("Packeta did not return a storage file id for %s." % name)
        return file_id

    # ------------------------------------------------------------------ #
    # Labels
    # ------------------------------------------------------------------ #
    def packet_label_pdf(self, packet_id, label_format="A6 on A6", offset=0):
        return self._decode_base64(self._call("packetLabelPdf", {
            "packetId": packet_id, "format": label_format, "offset": offset}))

    def packets_labels_pdf(self, packet_ids, label_format="A6 on A6", offset=0):
        return self._decode_base64(self._call("packetsLabelsPdf", {
            "packetIds": {"id": list(packet_ids)}, "format": label_format, "offset": offset}))

    def packet_label_zpl(self, packet_id, dpi=203):
        return self._unescape(self._call("packetLabelZpl", {"packetId": packet_id, "dpi": dpi}))

    def packet_courier_number(self, packet_id):
        """packetCourierNumberV2: returns (courier_number, carrier_name)."""
        result = self._call("packetCourierNumberV2", {"packetId": packet_id})
        if result is None:
            return "", ""
        courier_number = (result.findtext("courierNumber") or "").strip()
        if not courier_number and not list(result):
            courier_number = (result.text or "").strip()
        return courier_number, (result.findtext("carrierName") or "").strip()

    def packet_courier_label_pdf(self, packet_id, courier_number):
        """Carrier labels exist only in A6 (carrier must have apiAllowed = true)."""
        return self._decode_base64(self._call("packetCourierLabelPdf", {
            "packetId": packet_id, "courierNumber": courier_number}))

    def packets_courier_labels_pdf(self, packet_courier_numbers, label_format="A6 on A6", offset=0):
        """:param packet_courier_numbers: list of (packet_id, courier_number)"""
        return self._decode_base64(self._call("packetsCourierLabelsPdf", {
            "packetIdsWithCourierNumbers": {"packetIdWithCourierNumber": [
                {"packetId": packet_id, "courierNumber": number} for packet_id, number in packet_courier_numbers]},
            "offset": offset,
            "format": label_format,
        }))

    def packet_courier_label_zpl(self, packet_id, courier_number, dpi=300):
        return self._unescape(self._call("packetCourierLabelZpl", {
            "packetId": packet_id, "courierNumber": courier_number, "dpi": dpi}))

    # ------------------------------------------------------------------ #
    # Tracking / info
    # ------------------------------------------------------------------ #
    def packet_status(self, packet_id):
        return element_to_python(self._call("packetStatus", {"packetId": packet_id})) or {}

    def packet_tracking(self, packet_id):
        result = self._call("packetTracking", {"packetId": packet_id})
        return [element_to_python(rec) for rec in list(result)] if result is not None else []

    def packet_courier_tracking(self, packet_id):
        result = self._call("packetCourierTracking", {"packetId": packet_id})
        return [element_to_python(rec) for rec in list(result)] if result is not None else []

    def packet_info(self, packet_id):
        return element_to_python(self._call("packetInfo", {"packetId": packet_id})) or {}

    def packet_set_stored_until(self, packet_id, date_string):
        """Extend / change the last day the packet waits at the pickup point (YYYY-MM-DD)."""
        self._call("packetSetStoredUntil", {"packetId": packet_id, "date": date_string})
        return True

    # ------------------------------------------------------------------ #
    # Shipments (handover of several packets under one barcode)
    # ------------------------------------------------------------------ #
    def create_shipment(self, packet_ids):
        result = self._call("createShipment", {"packetIds": {"id": list(packet_ids)}})
        data = {
            "id": (result.findtext("id") or "").strip() if result is not None else "",
            "barcode": (result.findtext("barcode") or "").strip() if result is not None else "",
        }
        if not data["barcode"]:
            raise PacketaError("Packeta did not return a shipment barcode.")
        return data

    def barcode_png(self, barcode):
        return self._decode_base64(self._call("barcodePng", {"barcode": barcode}), what="barcode image")

    # ------------------------------------------------------------------ #
    # Sender
    # ------------------------------------------------------------------ #
    def sender_get_return_routing(self, sender_label):
        """Fails with SenderNotExists when the sender indication is unknown: used to check the setup."""
        result = self._call("senderGetReturnRouting", {"senderLabel": sender_label})
        return [(node.text or "").strip() for node in list(result)] if result is not None else []

    # ------------------------------------------------------------------ #
    # JSON feeds (pickup points, Z-BOXes, carriers, carrier pickup points)
    # ------------------------------------------------------------------ #
    @staticmethod
    def download_feed(api_key, feed, params=None, timeout=180):
        """feed: 'branch', 'box', 'carrier' or 'carrier_point'."""
        if not api_key:
            raise PacketaError("The Packeta API key is missing.")
        try:
            response = requests.get(PACKETA_FEED_URL % (api_key, feed), params=params or {}, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            raise PacketaError("Could not download the Packeta %s feed: %s" % (feed, exc))
        if response.status_code == 401:
            raise PacketaError("Packeta rejected the API key (HTTP 401) while downloading the %s feed." % feed)
        if response.status_code == 409:
            raise PacketaError("Packeta is generating the %s feed right now (HTTP 409), please retry later." % feed)
        if response.status_code != 200:
            raise PacketaError("Packeta %s feed answered HTTP %s." % (feed, response.status_code))
        try:
            return response.json()
        except ValueError:
            raise PacketaError("The Packeta %s feed is not valid JSON." % feed)
