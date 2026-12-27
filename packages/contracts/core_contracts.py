from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class AuthContract(ABC):
    @abstractmethod
    def has_permission(self, tenant_id: str, user_id: str, permission: str) -> bool:
        """Return True if user holds exact permission, module wildcard, or '*'."""

    @abstractmethod
    def check_abac(
        self,
        tenant_id: str,
        user_id: str,
        resource: str,
        action: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Evaluate attribute-based access policies (branch, department, owner, max amount)."""

    @abstractmethod
    def get_user(self, tenant_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """Return sanitized user dict (without password hash)."""

    @abstractmethod
    def list_users(self, tenant_id: str) -> List[Dict[str, Any]]:
        """Return all users in tenant."""


class AuditContract(ABC):
    @abstractmethod
    def log(
        self,
        tenant_id: str,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        old_values: Optional[Dict[str, Any]] = None,
        new_values: Optional[Dict[str, Any]] = None,
        ip_address: str = "",
    ) -> Dict[str, Any]:
        """Append immutable hash-chained audit entry."""


class ApprovalContract(ABC):
    @abstractmethod
    def request_approval(
        self,
        tenant_id: str,
        entity_type: str,
        entity_id: str,
        requested_by: str,
        amount: float = 0.0,
        discount_pct: float = 0.0,
        department: str = "",
        summary: str = "",
    ) -> Dict[str, Any]:
        """Create approval request matching configured maker-checker rules."""

    @abstractmethod
    def decide(
        self,
        tenant_id: str,
        request_id: str,
        approver_id: str,
        decision: str,
        comment: str = "",
    ) -> Dict[str, Any]:
        """Approve or reject a pending request (enforces maker != checker)."""

    @abstractmethod
    def list_pending(self, tenant_id: str) -> List[Dict[str, Any]]:
        """List pending approval requests for tenant."""


class StorageContract(ABC):
    @abstractmethod
    def put(self, tenant_id: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> Dict[str, Any]:
        """Store binary blob under tenant namespace."""

    @abstractmethod
    def get(self, tenant_id: str, key: str) -> bytes:
        """Retrieve binary blob under tenant namespace."""

    @abstractmethod
    def delete(self, tenant_id: str, key: str) -> bool:
        """Delete blob; return True if deleted."""

    @abstractmethod
    def list_keys(self, tenant_id: str, prefix: str = "") -> List[str]:
        """List keys stored under tenant namespace."""


class NotificationContract(ABC):
    @abstractmethod
    def dispatch(
        self,
        tenant_id: str,
        channel: str,
        recipient: str,
        subject: str,
        body: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Dispatch notification via in-app, email, push, or webhook channel."""
