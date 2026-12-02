"""Azure DevOps PR transport. It never completes a pull request or updates refs."""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from acp.storage import ACPError

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_OID = re.compile(r"^[0-9a-fA-F]{40}$")


def _branch(value: str) -> str:
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", value)
            or ".." in value or "//" in value or value.endswith(("/", ".lock"))):
        raise ACPError("invalid branch")
    return value


class AzureDevOps:
    def __init__(self, organization: str, project: str, repository: str,
                 *, token: str | None = None, transport=None):
        for value in (organization, project, repository):
            if not isinstance(value, str) or not _SEGMENT.fullmatch(value):
                raise ACPError("invalid Azure DevOps organization, project, or repository")
        self.base = ("https://dev.azure.com/" + quote(organization) + "/" + quote(project)
                     + "/_apis/git/repositories/" + quote(repository))
        self.token = token or os.getenv("ACP_AZURE_DEVOPS_TOKEN")
        if not self.token: raise ACPError("ACP_AZURE_DEVOPS_TOKEN is required", 5)
        self.transport = transport or urlopen

    def _request(self, method: str, path: str, *, params: dict | None = None,
                 body: dict | None = None) -> dict:
        query = urlencode({**(params or {}), "api-version": "7.1"})
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.base + path + "?" + query, data=data, method=method,
                          headers={"Authorization": "Bearer " + self.token,
                                   "Accept": "application/json",
                                   "Content-Type": "application/json"})
        try:
            with self.transport(request, timeout=15) as response:
                result = json.load(response)
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            # Do not log request headers or response bodies: they may contain secrets.
            raise ACPError("Azure DevOps request failed", 4) from exc
        if not isinstance(result, dict): raise ACPError("invalid Azure DevOps response", 4)
        return result

    def ref_oid(self, branch: str) -> str:
        full = "refs/heads/" + _branch(branch)
        result = self._request("GET", "/refs", params={"filter": full})
        values = result.get("value")
        if not isinstance(values, list): raise ACPError("invalid Azure DevOps refs response", 4)
        matches = [item for item in values if isinstance(item, dict) and item.get("name") == full]
        if len(matches) != 1 or not _OID.fullmatch(matches[0].get("objectId", "")):
            raise ACPError("Azure DevOps branch missing or ambiguous", 3)
        return matches[0]["objectId"].lower()

    def find_active_pr(self, source: str, target: str, marker: str) -> dict | None:
        source_ref, target_ref = "refs/heads/" + _branch(source), "refs/heads/" + _branch(target)
        result = self._request("GET", "/pullrequests", params={
            "searchCriteria.sourceRefName": source_ref,
            "searchCriteria.targetRefName": target_ref,
            "searchCriteria.status": "active", "$top": 100})
        values = result.get("value")
        if not isinstance(values, list): raise ACPError("invalid Azure DevOps PR response", 4)
        for item in values:
            if not isinstance(item, dict): continue
            if (item.get("sourceRefName") == source_ref and item.get("targetRefName") == target_ref
                    and marker in item.get("description", "") and item.get("status") == "active"):
                return item
        if len(values) >= 100: raise ACPError("Azure DevOps PR search requires pagination", 4)
        return None

    def create_pr(self, source: str, target: str, title: str, description: str) -> dict:
        if not title or not description: raise ACPError("PR title and description required")
        source, target = _branch(source), _branch(target)
        result = self._request("POST", "/pullrequests", body={
            "sourceRefName": "refs/heads/" + source,
            "targetRefName": "refs/heads/" + target,
            "title": title[:200], "description": description[:4000]})
        if (not isinstance(result.get("pullRequestId"), int) or result.get("status") != "active"
                or result.get("sourceRefName") != "refs/heads/" + source
                or result.get("targetRefName") != "refs/heads/" + target):
            raise ACPError("Azure DevOps did not confirm an active PR", 4)
        return result
