#!/usr/bin/env python3
"""
[DNA_TAG]
ORIGIN: RootBase
PILLAR: executive_judgment
PATH: mrs_higgins_core.py
[/DNA_TAG]

Mrs. Higgins — Executive Decision Layer
Author: BleakNarratives

She is NOT the pipeline. She is NOT the front desk.
She reads what the pipeline produced, judges whether any of it is working,
and tells you what to ship, what to kill, and what to fix first.

"I want to get paid Friday. Where is the invoice?
 What is preventing shipment? Kill the rest."

Usage:
    python3 mrs_higgins_core.py
    python3 mrs_higgins_core.py --json      # verdict JSON only, no banner
    python3 mrs_higgins_core.py --catalog   # catalog assessment only
"""

import os
import sys
import json
import glob
import argparse
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Paths — all relative to this file's location so it works from any cwd
# ---------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

LEDGER_PATH          = os.path.join(BASE_DIR, "income_summary.json")
PIPELINE_STATE_PATH  = os.path.join(BASE_DIR, "state", "pipeline_state.json")
ROUTING_LOG_PATH     = os.path.join(BASE_DIR, "front_desk_routing_log.json")
PACKAGES_DIR         = os.path.join(BASE_DIR, "saas_packages")
ASSESSMENT_PATH      = os.path.join(BASE_DIR, "saas_assessment_report.json")
VERDICT_PATH         = os.path.join(BASE_DIR, "mrs_higgins_verdict.json")
SCOUT_PATH           = os.path.join(BASE_DIR, "scout.py")

# ---------------------------------------------------------------------------
# What counts as a real market destination
# ---------------------------------------------------------------------------

REAL_PLATFORMS = {
    "Fiverr",
    "Upwork",
    "Nostr",
    "GitHub Marketplace",
    "Direct SaaS",
    "VS Code Extension",
    "API Service",
    "LinkedIn",
}

# Platforms that look like internal tools or invented destinations
# Used to generate a cleaner diagnosis message
INTERNAL_PLATFORMS = {
    "Boardroom", "Hotseat", "Scouts", "Askhole",
    "CRM", "Field Recon", "ERP Integrations",
    "Enterprise Dashboard", "Agent Logs", "Operational Dashboards",
    "Financial Dashboards", "Development Pipelines", "CI/CD",
    "Local Dev Environments",
}


# ---------------------------------------------------------------------------
# Mrs. Higgins
# ---------------------------------------------------------------------------

class MrsHiggins:
    """
    Executive judgment layer for the RootBase revenue pipeline.

    Reads existing pipeline outputs. Produces a verdict.
    Does not touch the pipeline. Does not route packages.
    Does not write invoices. That is Front Desk Lady's job.

    Higgins decides whether any of it is worth doing.
    """

    def __init__(self):
        self.timestamp = datetime.now(timezone.utc).isoformat()
        self._ledger   = None
        self._pipeline = None
        self._catalog  = None

    # -----------------------------------------------------------------------
    # 1. READ LEDGER
    # -----------------------------------------------------------------------

    def read_ledger(self) -> dict:
        """
        Read income_summary.json.
        Returns earned/pending/untracked counts plus a plain-English diagnosis.
        """
        result = {
            "earned":          0,
            "settled_count":   0,
            "pending_count":   0,
            "untracked_count": 0,
            "total_routed":    0,
            "last_generated":  None,
            "diagnosis":       None,
        }

        if not os.path.exists(LEDGER_PATH):
            result["diagnosis"] = (
                "MISSING: income_summary.json not found. "
                "Bookkeeper may not have run, or path is wrong."
            )
            self._ledger = result
            return result

        try:
            with open(LEDGER_PATH, "r") as f:
                data = json.load(f)

            result["last_generated"]  = data.get("generated_at")
            result["settled_count"]   = data.get("settled_count",   0)
            result["pending_count"]   = data.get("pending_count",   0)
            result["untracked_count"] = data.get("untracked_count", 0)
            result["total_routed"]    = data.get("total_routed",    0)
            result["earned"]          = len(data.get("settled", []))

            s = result["settled_count"]
            u = result["untracked_count"]
            r = result["total_routed"]

            if s == 0 and u > 0:
                result["diagnosis"] = (
                    f"BROKEN DELIVERY: {r} routes logged, 0 settled, {u} untracked. "
                    "Invoices are generated but never confirmed received. "
                    "Voltage/LNbits connection or actual platform posting is broken."
                )
            elif s == 0 and r == 0:
                result["diagnosis"] = "PIPELINE COLD: Nothing has been routed. Check FDL."
            else:
                result["diagnosis"] = f"OK: {s} settled out of {r} routed."

        except Exception as e:
            result["diagnosis"] = f"ERROR reading ledger: {e}"

        self._ledger = result
        return result

    # -----------------------------------------------------------------------
    # 2. CHECK PIPELINE
    # -----------------------------------------------------------------------

    def check_pipeline(self) -> dict:
        """
        Read pipeline_state.json and front_desk_routing_log.json.
        Detect fake platforms, dead scout, zero inbound.
        """
        result = {
            "last_run_status":  None,
            "scout_alive":      False,
            "fake_route_count": 0,
            "real_route_count": 0,
            "fake_routes":      [],     # sample, not exhaustive
            "fake_platforms_seen": [],
            "blockers":         [],
        }

        # -- Pipeline state file --
        if os.path.exists(PIPELINE_STATE_PATH):
            try:
                with open(PIPELINE_STATE_PATH, "r") as f:
                    state = json.load(f)
                result["last_run_status"] = state.get("last_run_status", "unknown")
            except Exception as e:
                result["blockers"].append(f"Cannot read pipeline_state.json: {e}")
        else:
            result["blockers"].append("MISSING: state/pipeline_state.json not found.")

        # -- Routing log — platform audit --
        # FDL can write to front_desk_routing_log.json (list) or
        # income_summary.json carries the same data in "untracked".
        # Try the explicit routing log first, fall back to ledger untracked.
        routes = []
        if os.path.exists(ROUTING_LOG_PATH):
            try:
                with open(ROUTING_LOG_PATH, "r") as f:
                    raw = json.load(f)
                if isinstance(raw, list):
                    routes = raw
                elif isinstance(raw, dict):
                    routes = raw.get("untracked", [])
            except Exception as e:
                result["blockers"].append(f"Cannot read routing log: {e}")

        # Fall back to income_summary untracked if routing log is empty
        if not routes and os.path.exists(LEDGER_PATH):
            try:
                with open(LEDGER_PATH, "r") as f:
                    ledger_data = json.load(f)
                routes = ledger_data.get("untracked", [])
            except Exception:
                pass

        if not routes:
            result["blockers"].append(
                "No route data found. Cannot audit platform destinations."
            )

        fake_platforms_seen = set()
        fake_sample = []

        for entry in routes:
            platform = entry.get("platform", "")
            if platform in REAL_PLATFORMS:
                result["real_route_count"] += 1
            else:
                result["fake_route_count"] += 1
                fake_platforms_seen.add(platform)
                if len(fake_sample) < 10:   # keep sample small
                    fake_sample.append({
                        "package":  entry.get("package", "?"),
                        "platform": platform,
                    })

        result["fake_platforms_seen"] = sorted(fake_platforms_seen)
        result["fake_routes"]         = fake_sample

        if result["fake_route_count"] > 0:
            result["blockers"].append(
                f"FAKE PLATFORMS: {result['fake_route_count']} routes went to "
                f"non-market destinations: {result['fake_platforms_seen']}. "
                "These are internal tools or invented names — not places anyone buys from."
            )

        # -- Scout status --
        if os.path.exists(SCOUT_PATH):
            try:
                with open(SCOUT_PATH, "r") as f:
                    content = f.read()
                # Disabled if tiny, or explicitly says disabled
                is_stub = len(content.strip()) < 300
                says_disabled = "disabled" in content.lower()
                if is_stub or says_disabled:
                    result["scout_alive"] = False
                    result["blockers"].append(
                        "SCOUT DEAD: scout.py exists but is disabled or a stub. "
                        "Zero inbound lead signal. Pipeline is outbound-only into a void."
                    )
                else:
                    result["scout_alive"] = True
            except Exception as e:
                result["blockers"].append(f"Cannot read scout.py: {e}")
        else:
            result["scout_alive"] = False
            result["blockers"].append(
                "SCOUT MISSING: scout.py not found. No inbound signal."
            )

        self._pipeline = result
        return result

    # -----------------------------------------------------------------------
    # 3. ASSESS CATALOG
    # -----------------------------------------------------------------------

    def assess_catalog(self) -> dict:
        """
        Read saas_packages/*.json.
        Per package: does it have real platforms? Real content?
        Returns ship / defer / kill lists with reasons.
        """
        result = {
            "total_packages": 0,
            "ship":           [],
            "defer":          [],
            "kill":           [],
            "reason_map":     {},
        }

        if not os.path.exists(PACKAGES_DIR):
            result["reason_map"]["ERROR"] = "saas_packages/ directory not found."
            self._catalog = result
            return result

        package_files = sorted(glob.glob(os.path.join(PACKAGES_DIR, "*.json")))
        result["total_packages"] = len(package_files)

        for filepath in package_files:
            filename = os.path.basename(filepath)
            try:
                with open(filepath, "r") as f:
                    pkg = json.load(f)
            except Exception as e:
                result["kill"].append(filename)
                result["reason_map"][filename] = f"Unreadable JSON: {e}"
                continue

            name        = pkg.get("name", filename)
            platforms   = pkg.get("target_platforms", [])
            features    = pkg.get("features", [])
            description = pkg.get("description", "").strip()
            tagline     = pkg.get("tagline", "").strip()

            real_platforms  = [p for p in platforms if p in REAL_PLATFORMS]
            fake_platforms  = [p for p in platforms if p not in REAL_PLATFORMS]
            has_real        = len(real_platforms) > 0
            has_content     = len(features) > 0 or len(description) > 20
            has_description = len(description) > 20 or len(tagline) > 10

            kill_reasons = []

            # No real platform at all
            if platforms and not has_real:
                kill_reasons.append(
                    f"All target platforms are fake/internal: {fake_platforms}"
                )

            # Completely empty spec
            if not has_content and not has_description:
                kill_reasons.append("No features and no description — placeholder only.")

            if kill_reasons:
                result["kill"].append(name)
                result["reason_map"][name] = " | ".join(kill_reasons)
                continue

            # Defer — has a real platform but spec is thin
            if has_real and not has_content:
                result["defer"].append(name)
                result["reason_map"][name] = (
                    f"Real platform(s) {real_platforms} but content is thin. "
                    "Needs features or description before routing."
                )
                continue

            # Also defer if it has fake platforms mixed in (warn but don't kill)
            if has_real and fake_platforms:
                result["defer"].append(name)
                result["reason_map"][name] = (
                    f"Has real platforms {real_platforms} but also fake ones "
                    f"{fake_platforms}. Clean the fake platforms, then ship."
                )
                continue

            # Ship — real platforms, real content
            result["ship"].append(name)
            result["reason_map"][name] = (
                f"Ready. Platforms: {real_platforms}"
            )

        self._catalog = result
        return result

    # -----------------------------------------------------------------------
    # 4. PRODUCE VERDICT
    # -----------------------------------------------------------------------

    def produce_verdict(self, json_only: bool = False) -> dict:
        """
        Run all three assessments.
        Write mrs_higgins_verdict.json.
        Print executive summary to stdout.
        """
        ledger   = self.read_ledger()
        pipeline = self.check_pipeline()
        catalog  = self.assess_catalog()

        summary = self._build_summary(ledger, pipeline, catalog)

        verdict = {
            "generated_at": self.timestamp,
            "executive_summary": summary,
            "ledger":   ledger,
            "pipeline": pipeline,
            "catalog": {
                "total":       catalog["total_packages"],
                "ship_count":  len(catalog["ship"]),
                "defer_count": len(catalog["defer"]),
                "kill_count":  len(catalog["kill"]),
                "ship":        catalog["ship"],
                "defer":       catalog["defer"],
                "kill":        catalog["kill"],
                "reason_map":  catalog["reason_map"],
            },
        }

        # Write verdict file
        try:
            with open(VERDICT_PATH, "w") as f:
                json.dump(verdict, f, indent=2)
        except Exception as e:
            print(f"[WARN] Could not write verdict file: {e}", file=sys.stderr)

        if json_only:
            print(json.dumps(verdict, indent=2))
        else:
            print(summary)

        return verdict

    # -----------------------------------------------------------------------
    # Summary builder — plain English, no corporate fluff
    # -----------------------------------------------------------------------

    def _build_summary(self, ledger, pipeline, catalog) -> str:
        sep  = "=" * 62
        sep2 = "-" * 62
        lines = [
            sep,
            "  MRS. HIGGINS — EXECUTIVE VERDICT",
            f"  {self.timestamp}",
            sep,
        ]

        # Money
        lines += ["\n[ MONEY ]", f"  {ledger['diagnosis']}"]
        if ledger["last_generated"]:
            lines.append(f"  Ledger generated: {ledger['last_generated']}")

        # Pipeline
        lines.append("\n[ PIPELINE ]")
        status = pipeline.get("last_run_status") or "unknown"
        lines.append(f"  Last run status: {status}")
        lines.append(
            f"  Real routes: {pipeline['real_route_count']}  |  "
            f"Fake routes: {pipeline['fake_route_count']}"
        )
        if pipeline["blockers"]:
            for b in pipeline["blockers"]:
                lines.append(f"\n  !! {b}")
        else:
            lines.append("  No pipeline blockers detected.")

        if pipeline["fake_routes"]:
            lines.append("\n  Fake route sample:")
            for r in pipeline["fake_routes"][:5]:
                lines.append(f"    {r['package']}  →  {r['platform']}")
            if pipeline["fake_route_count"] > 5:
                lines.append(
                    f"    ... and {pipeline['fake_route_count'] - 5} more."
                )

        # Catalog
        lines.append("\n[ CATALOG ]")
        lines.append(
            f"  {catalog['total_packages']} packages  →  "
            f"SHIP {len(catalog['ship'])}  /  "
            f"DEFER {len(catalog['defer'])}  /  "
            f"KILL {len(catalog['kill'])}"
        )

        if catalog["ship"]:
            lines.append("\n  SHIP (ready to route):")
            for name in catalog["ship"]:
                lines.append(f"    +  {name}")

        if catalog["defer"]:
            lines.append("\n  DEFER (needs work first):")
            for name in catalog["defer"]:
                reason = catalog["reason_map"].get(name, "")
                lines.append(f"    ~  {name}")
                lines.append(f"       {reason}")

        if catalog["kill"]:
            lines.append("\n  KILL (remove from active catalog):")
            for name in catalog["kill"]:
                reason = catalog["reason_map"].get(name, "")
                lines.append(f"    x  {name}")
                lines.append(f"       {reason}")

        # Priority call — ordered, not a list of suggestions
        lines.append(f"\n[ WHAT TO FIX FIRST ]\n  {sep2}")
        priority = 1

        if pipeline["fake_route_count"] > 0:
            lines.append(
                f"  {priority}. Clean {pipeline['fake_route_count']} fake platform entries "
                "from saas_packages/.\n"
                "     They route to nowhere. They are not platforms."
            )
            priority += 1

        if ledger["settled_count"] == 0 and ledger["untracked_count"] > 0:
            lines.append(
                f"  {priority}. Verify invoice delivery before running the pipeline again.\n"
                "     79 routes. 0 settled. The machine is not broken — "
                "it just has no mouth."
            )
            priority += 1

        if not pipeline["scout_alive"]:
            lines.append(
                f"  {priority}. Replace dead scout with a manual leads file.\n"
                "     One real lead beats 79 fake routes."
            )
            priority += 1

        if priority == 1:
            lines.append("  Nothing critical. Run the catalog cleanup and route the SHIP list.")

        lines += [
            f"\n  {sep2}",
            '  "Fix the delivery before you count the money."',
            f"  Verdict written to: {VERDICT_PATH}",
            sep,
        ]

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Mrs. Higgins — executive judgment layer"
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw verdict JSON instead of the executive summary",
    )
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="Run catalog assessment only (no ledger, no pipeline check)",
    )
    args = parser.parse_args()

    higgins = MrsHiggins()

    if args.catalog:
        catalog = higgins.assess_catalog()
        print(json.dumps(catalog, indent=2))
    else:
        higgins.produce_verdict(json_only=args.json)
