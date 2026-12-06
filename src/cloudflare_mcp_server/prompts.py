"""MCP prompts: one-click workflows that steer the model through the right tools."""

from __future__ import annotations

from dataclasses import dataclass

NO_FIX = "Don't run any change until I say yes to it."


@dataclass(frozen=True)
class PromptSpec:
    name: str
    title: str
    description: str
    template: str
    arguments: tuple[tuple[str, str, bool], ...] = ()  # (name, description, required)
    tools: tuple[str, ...] = ()  # only offered when these tools are loaded

    def render(self, args: dict[str, str]) -> str:
        missing = [n for n, _, req in self.arguments if req and not (args.get(n) or "").strip()]
        if missing:
            raise ValueError(f"{self.name} needs: {', '.join(missing)}")
        values = {n: (args.get(n) or "").strip() for n, _, _ in self.arguments}
        return self.template.format(**values)


PROMPTS = [
    PromptSpec(
        "audit_account",
        "Audit my Cloudflare account",
        "A full review of the account with the most important fixes first.",
        "Audit my Cloudflare account. Run review_all, then for anything it skipped tell me which token "
        "permission would let it run. Summarize the score per area, then walk through the high and "
        "critical findings first: what's wrong, why it matters, and the exact fix. Group the rest by area. "
        + NO_FIX,
        tools=("review_all",),
    ),
    PromptSpec(
        "harden_zone",
        "Harden this zone",
        "Security review of one domain with a prioritized fix list.",
        "Harden the zone {zone}. Run review_zone for it, and explain_rules to see what WAF, rate limiting "
        "and other rules already run. Then give me a prioritized list: TLS and HTTPS settings, DNS "
        "(dangling records, exposed origin IPs, SPF/DMARC/CAA, DNSSEC), and missing protections. For each, "
        "the setting or call that fixes it. " + NO_FIX,
        (("zone", "Domain or zone ID", True),),
        ("review_zone", "explain_rules"),
    ),
    PromptSpec(
        "investigate_5xx",
        "Why is my site returning 5xx?",
        "Find where server errors come from: origin, Worker or Cloudflare.",
        "My site {zone} is returning 5xx errors. Use review_traffic and get_zone_analytics for the status "
        "codes over the last {days} days (default 7), find which Workers serve the zone with "
        "list_worker_routes, and check their errors with query_worker_logs (errors_only). If the codes are "
        "52x, explain what each means for the origin. Use cf_docs_search for Cloudflare's 5xx guidance. "
        "Tell me the most likely cause and what to check next.",
        (("zone", "Domain or zone ID", True), ("days", "How many days to look back", False)),
        ("review_traffic", "get_zone_analytics"),
    ),
    PromptSpec(
        "setup_domain",
        "Set up a new domain",
        "Add a domain to Cloudflare with sane defaults.",
        "Help me set up {domain} on Cloudflare. Check with list_zones whether it's already there. If not, "
        "plan it with project_plan (type zone) and show me the nameservers to set at my registrar. Then "
        "propose the basics: SSL Full (strict), minimum TLS 1.2, Always Use HTTPS, DNSSEC, and SPF/DMARC "
        "records (null SPF and p=reject if the domain sends no mail). " + NO_FIX,
        (("domain", "The domain, e.g. example.com", True),),
        ("list_zones", "project_plan"),
    ),
    PromptSpec(
        "move_dns",
        "Move DNS to Cloudflare",
        "Bring a zone's records over from another DNS host without breaking mail or the site.",
        "I'm moving DNS for {domain} to Cloudflare. Ask me for an export (BIND zone file) from the current "
        "host if I haven't pasted one. Compare it with what's in Cloudflare using dns_plan (or "
        "export_dns_records), point out records that are often missed (MX, DKIM/SPF/DMARC TXT, CAA, SRV, "
        "_acme-challenge), and which records should be proxied. Then tell me the order to cut over safely. "
        + NO_FIX,
        (("domain", "The domain", True),),
        ("dns_plan",),
    ),
    PromptSpec(
        "ship_worker",
        "Ship a Worker with D1 + KV",
        "Plan and check what a Worker project needs before deploying.",
        "I want to ship the Worker project at {path}. Run project_inspect on it to see what's missing in "
        "the account and what differs from production. Use project_plan for any resources to create (D1, "
        "KV, R2, queues, Vectorize, custom domain), and show the Wrangler config to add. Check limits with "
        "cf_limits for anything that might be tight. " + NO_FIX,
        (("path", "Project folder", True),),
        ("project_inspect", "project_plan"),
    ),
    PromptSpec(
        "clean_up",
        "Clean up unused resources",
        "Find idle Workers, empty databases, stale tokens and other leftovers.",
        "Find unused things in my Cloudflare account. Run review_workers, review_storage, review_zero_trust "
        "and review_account with min_severity info, and collect the idle Workers, empty D1 databases and KV "
        "namespaces, never-connected tunnels, expired service tokens, unused API tokens and stale "
        "invitations. List them as a table with how sure you are each is unused. Don't delete anything; "
        "I'll pick.",
        tools=("review_workers", "review_storage"),
    ),
    PromptSpec(
        "explain_rules",
        "Explain my rules",
        "A plain-language walk through everything a zone does to a request.",
        "Explain what happens to a request to {zone}, in order. Use explain_rules for the rulesets by phase "
        "and get_zone_settings for the security and cache settings. For each rule say in plain words what "
        "it matches and does, point out rules that overlap, never match, or are disabled, and anything "
        "risky (skips, bypasses, broad allows).",
        (("zone", "Domain or zone ID", True),),
        ("explain_rules", "get_zone_settings"),
    ),
]
