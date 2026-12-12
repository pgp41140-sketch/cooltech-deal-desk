# CoolTech Deal Desk (LangGraph MVP)

> **Fictional data, for academic demo only.** CoolTech Engineering is a made-up company. Customer and competitor names are real companies used only as recognisable examples; every price, discount, payment record, churn risk, buyer behaviour and competitor figure in this project is invented and says nothing about those companies.

A multi-agent B2B deal desk for a fictional industrial HVAC company, CoolTech.
The agents negotiate equipment, AMC and spares deals inside policy guardrails.

## What is built
| Agent / part | File | LLM? |
|---|---|---|
| Lead Generation Agent (website visitor → personal negotiation link by email) | app/agents/lead_gen.py | LLM writes the invite, template fallback |
| Request Parser (free text → BuyerRequest) | app/agents/parser.py | LLM, regex fallback |
| Customer Value Agent (tier, LCV, discount ceiling) | app/agents/customer_value.py | No |
| Competitor Pricing Agent (benchmarks, bluff check) | app/agents/competitor_pricing.py | No |
| Policy RAG (Chroma over policy.md + live policy updates) | app/tools/rag.py | No (local embeddings) |
| Negotiation guardrails (NG rules, enforced in code) | data/negotiation_guardrails.md, app/guardrails.py | Checks every LLM output |
| LLM-led strategy (LLM picks each move from a policy-safe menu) | app/agents/llm_strategy.py | Yes, rules fallback |
| Deal Strategist (give-get packages + buyer message) | app/agents/strategist.py | Code builds and pre-checks packages; LLM picks one and writes the message |
| Margin Guard (Approve / Escalate / Block + rule IDs) | app/agents/margin_guard.py | No |
| Human Approval (LangGraph interrupt) + Send Offer + Close Deal | app/agents/deal_flow.py | No |
| Buyer Bot (4 personas, or you type as the buyer) | app/agents/buyer_bot.py | LLM, scripted fallback |
| Purchase order approval (manager approves by email link → PO PDF) | app/tools/purchase_order.py | No |
| Pricing engine | app/tools/pricing_calc.py | No |
| Graph wiring | app/graph.py | |
| Streamlit app: start page (Sales, Strategy, Manager) | ui/main.py, ui/common.py | |
| Public CoolTech website with sign-up / login pop-up (`?page=site`) | ui/views/site.py | |
| Buyer portal opened from the invite email (`?invite=<token>`) | ui/views/portal.py | |
| Manager Approvals (login): PO status + live-negotiation exceptions; POs approved from email (ui/views/po_decision.py) | ui/views/manager.py | |
| Sales Negotiation (no login, follows saved strategy settings) | ui/views/deal_desk.py | |
| Negotiation Strategy (login): strategy, buyer mode, persona / customer | ui/views/strategy.py, app/settings_store.py | |
| LangSmith tracing labels | app/tracing.py | |

**Rule of the project: the LLM never does maths and never decides what is allowed.**
The Strategist's LLM can only choose between packages Margin Guard has already approved, and
an output check throws away any message that mentions costs/margins or quotes a % that isn't in
those packages (then a safe template message is used instead).

## Two strategy modes
| Mode | Who decides each round's move | When |
|---|---|---|
| **LLM decides** (default when a Groq key is set) | Groq reads the buyer's message, the customer profile and market brief, and picks 1–2 moves from a menu: open low/mid/high, concede 0.5/1/2 points, match the ask, add a give (training, warranty, spares rate, Net 45, lower advance), switch to a 5-year AMC, hold firm, or best and final. It also writes the message and explains its reasoning (shown in the UI). | Live demo |
| **Fixed rules** | The coded concession plan below. | No key / no internet, tests |

Safety in LLM mode: every move on the menu is priced and checked by Margin Guard **before** the LLM sees
it, discounts can't pass the customer's justified ceiling or rise more than 2 points in one round, Margin
Guard checks the final offer again, and the message goes through the output check. If the LLM returns
anything unusable, that round falls back to the fixed rules. Switch modes in the Streamlit sidebar or
with `python run_negotiation.py --strategy rules`.

## How the fixed-rules Strategist negotiates
- **Shrinking concessions:** equipment discount goes 70% → 85% → 100% (at most 2 increases) of the customer's justified
  ceiling (for Cipla: 7% → 8.5% → 9.5% → 10%), never above it and never more than the buyer asked for.
- **A new non-price give every round,** chosen by what the buyer values: warranty extension, free training,
  better spares rate, Net 45, or a lower advance. Every give is checked by Margin Guard first.
- **A fresh message every round:** what's new since the last offer, total savings in ₹, why the package
  suits this buyer, and a different closing line. Competitor claims are answered on facts.
- **Best and final:** when nothing is left to give, it says so (worded differently each time), offers the
  5-year option or a call with the Sales Head. After 4 rounds the final negotiated offer goes to the manager for approval (POL-13.2).

## The negotiation graph
```
Website visitor → Lead Generation Agent → email with link → buyer opens ?invite=<token>
                                                         │
START → Parser                                           │
   ┌────────┼─────────┐  (parallel)                      │
Customer  Competitor  Policy                             │
 Value     Pricing     RAG                               │
   └────────┼─────────┘                                  │
        Strategist → Margin Guard ─APPROVE─> Send Offer ─┤
            ↑  BLOCK (max 3)  │ESCALATE                   ↓
            └─────────────────┤                     Buyer turn
                     Human Approval (pause)          │ counter / walk threat → back to Parser
                     approve → Send Offer            │ explicit acceptance ONLY
                     reject  → Send Message (hold)   └──> Close Deal (WON)
```

## Manager approval, quotation and email
- **After round 4** without agreement, the **final negotiated offer** (the exact offer on the table and its
  contract value) goes to the manager. Approve: it is sent to the buyer as the manager-approved final offer
  and no further concessions are made. Reject: the negotiation continues.
- **Deals above ₹1 crore** (POL-1.2) are approved once, on the **final value the buyer accepted**. There is
  no approval pause on intermediate offers any more.
- **When the buyer accepts**, `app/tools/quotation.py` creates a quotation / pro-forma invoice PDF
  (line items from the pricing engine, GST 18%, payment terms; never costs or margins) in
  `outputs/quotations/`, and emails it to the procurement division (`PROCUREMENT_EMAIL`).
  Without SMTP settings in `.env` the email is saved as a `.eml` file in `outputs/outbox/` instead.
  For Gmail use `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587` and a Google **App Password**.
- **Post-deal action plan (after the manager approves).** Only when the manager approves the purchase order,
  `app/tools/action_plan.py` builds a department action plan
  PDF (`outputs/action_plans/AP-....pdf`): key dates, a Gantt timeline to handover, and a task list per
  department (Sales, Finance, Procurement, Projects, Manufacturing, Quality, Logistics, Installation,
  Service & AMC). The plan starts on the date the negotiation closed, its scope table is the final
  negotiated equipment, AMC and spares, and its steps change with the customer's industry (pharma GMP
  validation, data centre MOP and IST, hospital ICRA, mall night work, plant shutdown windows and more).
  Dates come from the accepted lead time, payment terms, delivery city and AMC. It is
  emailed with the PDF attached to `ACTION_PLAN_EMAIL`, or to `PROCUREMENT_EMAIL` when that is not set.
- **Purchase order approval (right after acceptance).** `app/tools/purchase_order.py` emails the manager
  (quotation PDF attached, proposed schedule) (`MANAGER_EMAIL`, else
  `PROCUREMENT_EMAIL`) with **Approve** and **Reject** links. Purchase orders are decided **only from this email**: each link
  opens a one-click confirmation page (no sign-in; the private link is the authority). The Manager
  Approvals window only shows PO status and documents. Approve creates the action plan (emailed to the departments) and the purchase order PDF
  (`outputs/purchase_orders/PO-....pdf`) and emails the departments that manufacturing starts; Reject
  needs a comment and tells Sales. Links use `APP_URL` (set it to your hosted address).

## Lead generation (public website)
The app opens on the public website: `http://localhost:8600/` (also `?page=site`). Staff reach the Deal Desk
sign-in through the **AI Deal Desk** button in the website's top bar (`?page=desk`). A **pop-up** asks the visitor to
**sign up** (name, email, password, industry) or **log in**. Passwords are stored only as salted hashes
(`outputs/portal/accounts.json`). On sign-up the **Lead Generation Agent** registers a prospect account,
writes a personal invitation and emails a link like `APP_URL/?invite=<token>`; logging in emails the same
link again. The link is sent **only by email** and is never shown on the website. It opens a buyer-only
negotiation chat. Exceptions there (Net 60, final-offer review) wait in the Manager Approvals window.
Without SMTP settings the email is saved in `outputs/outbox/` (open the .eml file to get the link).

## Negotiation guardrails (strict)
The rulebook is `data/negotiation_guardrails.md` (30+ rules, IDs NG-1.1 to NG-7.2). It is given to the
LLM in every negotiating prompt, and every rule marked **[code]** is also enforced in Python by
`app/guardrails.py`, so the LLM cannot break it even if it tries. A test checks that every [code] rule
is referenced in the code.

| Area | What is enforced |
|---|---|
| **Only acceptance ends a deal** (NG-1) | The deal closes only on an explicit, unconditional "yes" to an offer we actually sent. "Agreed in principle", "deal if…", "fine, but Net 60" or a new number count as counters. Walk-away threats switch to retention mode. Manager rejections and policy blocks send a holding message and a question. After 4 rounds the final negotiated offer goes to the manager for approval (POL-13.2), but the negotiation stays open. Every message ends with a next step. Deals are never recorded as "lost". |
| **Levers** (NG-2) | 11 policy-checked levers: discount, AMC 3→5 years, free installation, training, warranty +12 months, spares 2 yr at 8%, spares 3 yr at 10% (new), Net 45, 20% advance, fixed AMC price, Sales Head sign-off over ₹1 crore. Plus "get" moves: ask for commitment, ask for priorities, ask for the written competitor quote. Max 2 moves and 2 points per round, steps must shrink, 0.5 points if the buyer hasn't moved, and concessions are never taken back. The negotiation is driven by the buyer's ask: only the levers the buyer asked about move (a Net 60 ask moves payment terms only, Net 30 → Net 45 → Net 60 with Finance approval, never Net 90; the discount goes up only when the buyer asks for one), the equipment discount can go up in at most 2 rounds, every lever has a hard maximum, and at the maximum the agent says "I can't go beyond…" and then states the final price, after which the manager reviews. |
| **No hallucination** (NG-3) | Every %, ₹ amount, Net days, hours, years and quantity in an LLM message must come from the computed offer or the buyer's own words. In LLM-led mode the LLM writes no ₹ amounts at all: code appends the exact package line. No "free" items that aren't free, no guarantees or invented deadlines, no unknown or disparaged competitors, no costs/margins/ceilings, no repeats, max 200 words. Any violation: the LLM message is thrown away and the code-written one is sent. |
| **Reading the buyer** (NG-4) | Values the LLM parser extracts must appear in the buyer's text, otherwise the rule-based reading is used. |
| **Audit** (NG-5) | Every guardrail action is logged with its NG ID and shown in the 🚧 Negotiation guardrails panel on the Sales page. |

## How to run
```bash
cd cooltech-deal-desk
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt

streamlit run ui/main.py                      # the app: start page → Sales Negotiation / Negotiation Strategy
python run_negotiation.py                     # same negotiation in the terminal
python run_negotiation.py --persona service_first    # ₹2 crore deal: you approve as the Sales Head
python run_negotiation.py --you               # you type the buyer's messages
python run_negotiation.py --all               # all 4 personas back to back
python -m pytest -q                           # 129 tests

python run_margin_guard_demo.py               # Margin Guard alone on the Cipla deal
python run_analysis_demo.py                   # the three analysis agents alone
```
**Without an API key** everything runs in offline rule mode (scripted buyer, regex parser,
template messages). The negotiation and all numbers are the same, so the demo never depends
on the internet.

**With Groq (the only LLM this project uses):** copy `.env.example` to `.env` and paste your free
key from https://console.groq.com/keys as `GROQ_API_KEY=...`. The default model is
`llama-3.3-70b-versatile` (change it with `GROQ_MODEL`). The sidebar of the Streamlit screen shows
which mode is active. If Groq fails mid-demo (rate limit, no internet), each agent falls back to its
rule-based version instead of crashing. Set `COOLTECH_LLM=offline` to force rule mode.

The first run downloads a small embedding model for the RAG (~80 MB, free). To skip it, set
`COOLTECH_EMBEDDINGS=hash`.

## Pages and logins
The app opens on a start page with an industrial HVAC background, blue gradients and two cards. The Negotiation Strategy card shows its demo login in the card footer.

| Page | Login | What it does |
|---|---|---|
| Sales Negotiation | none (open) | The buyer chat, manager approval, quotation download, plus **Ask the policy** and the **Audit log** on the right. Strategy and buyer mode come from the Negotiation Strategy page. In live buyer mode the **customer account** is picked right next to the buyer's chat box (locked once the first message is sent). |
| Negotiation Strategy | `strategy` / `strategy@123` | Choose LLM or fixed rules, and Buyer Bot persona or live buyer. **Save settings** writes `settings/negotiation_settings.json`, which the Sales page reads. |

Change the logins in `.env` with `COOLTECH_STRATEGY_USER` and `COOLTECH_STRATEGY_PASSWORD`. If settings change while a negotiation is running, the Sales page shows a notice and
the new settings apply from the next **New negotiation**. (This is a demo login, not production security.)

## LangSmith tracing (optional, free)
See every agent step of a negotiation as a visual trace, which is great for the live demo and the viva.
1. Make a free account at https://smith.langchain.com and create an API key (Settings → API Keys).
2. Add to `.env`:
```
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_AGENT_ID=cool-tech
LANGSMITH_AGENT_ENVIRONMENT=local
```
Do not also set `LANGSMITH_PROJECT`: with an agent ID set, LangSmith would trace nothing, so the app removes it.
If you leave out the last three lines, `app/tracing.py` fills in these same values.
3. Restart Streamlit. The Sales page header shows "LangSmith tracing: on (agent cool-tech, local)".
4. Run a negotiation, then open LangSmith → All agents → `cool-tech` → environment `local`. Each run is named
`negotiation:<persona>:<customer>`, and all rounds of one negotiation share one thread.

## The five demo personas
| Persona | Account | What it shows |
|---|---|---|
| tough_negotiator | Cipla | 22% + Net 90 ask → 3 rounds (7% → 8.5% → 10%; Net 45, then Net 60 after Finance approval; nothing else added because the buyer didn't ask) → closes at ₹64.1L TCV |
| fake_quote | Phoenix Marketcity | fake "20% cheaper" claim flagged as a bluff; slow payer kept at Net 30 |
| long_credit | DLF Cyber City | trades credit (Net 45) for discount |
| service_first | Yotta Data Services | deal over ₹1 crore → pauses for manager approval |

## How the RAG works (dynamic policy)
1. `policy.md` plus every `.md` / `.txt` file in `data/policy_updates/` is split into one chunk per rule,
   tagged with its section. Rules do **not** need a code: a plain-English bullet or paragraph gets an
   automatic ID (for example `POL-14.A1` in policy.md, or `UPD-1212.0915.00-1` for an update file).
   An update can also restate an existing ID (e.g. `**POL-6.3** ...`) to replace that rule.
2. Chunks are embedded and stored in Chroma.
3. The index refreshes itself: add, edit or delete a policy file and the next lookup re-indexes it,
   with no restart. Removed rules are dropped from the index.
4. Every round, the LLM Strategist searches the policy with the buyer's latest message and gets the
   current wording of the matching rules, so a new rule applies from the next message.
5. `get_rule("POL-7.3")` returns the exact text (for Margin Guard to quote).
6. On the **Negotiation Strategy** page, the **Company policy (live)** section lets you add rules in
   plain English, upload a policy file, and remove updates.

Money limits (margin floors, discount caps, payment terms) are also enforced in code by Margin Guard
as a safety net, so a badly written policy update can never give away margin.

## Folder structure
```
cooltech-deal-desk/
├── data/               policy.md, negotiation_guardrails.md, CSVs, buyer_personas.md, README.md
├── app/
│   ├── state.py        DealState
│   ├── schemas.py      Offer, BuyerRequest ...
│   ├── graph.py        LangGraph nodes and edges
│   ├── llm.py          picks the LLM (or offline mode)
│   ├── prompts/        one prompt file per LLM agent
│   ├── agents/         input_guard, parser, customer_value, competitor_pricing,
│   │                   strategist, margin_guard, buyer_bot, deal_flow
│   └── tools/          pricing_calc.py, rag.py, data_loader.py
├── tests/              scenario tests for every part
├── scenarios.py        the Cipla demo request and offers
├── ui/main.py          app entry (login), ui/views/ = Sales Negotiation + Negotiation Strategy
├── run_negotiation.py      full negotiation (bot or you as buyer)
├── run_margin_guard_demo.py
└── run_analysis_demo.py
```
