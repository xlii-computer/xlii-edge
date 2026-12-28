"""Shared Commands-menu console catalog (flavor-aware Packages)."""

from __future__ import annotations

from xlii.console_catalog import (
    CATEGORY_ORDER,
    commands_for,
    console_categories,
    needs_placeholder,
    package_manager_label,
)


def test_category_order_and_base_sets():
    """source: shape"""
    cats = console_categories(package_manager="apt")
    assert list(cats) == list(CATEGORY_ORDER) or all(n in cats for n in CATEGORY_ORDER)
    assert "htop" in cats["System"]
    assert "ip a" in cats["Network"]
    assert any("rg" in c for c in cats["Searches"])


def test_packages_follow_package_manager():
    """source: shape"""
    apt = commands_for("Packages", package_manager="apt")
    assert any("apt install" in c for c in apt)
    dnf = commands_for("Packages", package_manager="dnf")
    assert any("dnf install" in c for c in dnf)
    pac = commands_for("Packages", package_manager="pacman")
    assert any("pacman" in c for c in pac)
    brew = commands_for("Packages", package_manager="brew")
    assert any(c.startswith("brew") for c in brew)


def test_needs_placeholder():
    """source: shape"""
    assert needs_placeholder("ping -c 4 <host>")
    assert not needs_placeholder("htop")


def test_package_manager_label_is_string():
    # Best-effort probe — just must not raise.
    """source: shape"""
    assert isinstance(package_manager_label(), str)


def test_system_shortcuts_can_check_and_sync_the_clock():
    """source: owner 2026-11-01 "that should be something in the sysem commands in the top dropdown menu" """
    system = commands_for("System")
    assert "timedatectl" in system
    assert "sudo timedatectl set-ntp true" in system
    assert "sudo ntpdate pool.ntp.org" in system
    assert not any(needs_placeholder(c) for c in system if "time" in c or "ntp" in c)
