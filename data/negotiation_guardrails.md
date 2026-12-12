# CoolTech Engineering — Negotiation Guardrails (v1.0)

These guardrails sit on top of the Commercial Deal Policy (policy.md). The policy says
WHAT we may offer. The guardrails say HOW the agents must negotiate and talk.
Every guardrail has an ID (NG-x.y). The ones marked [code] are enforced in Python
(app/guardrails.py and the agents), so the LLM cannot break them even if it tries.
The rest are instructions the LLM is given in every prompt.

## NG-1. The negotiation only ends when the buyer accepts

- **NG-1.1** [code] A deal is closed ONLY when the buyer explicitly and unconditionally accepts an offer that we have actually sent. Nothing else ends the negotiation.
- **NG-1.2** [code] Conditional or partial agreement is a counter-offer, not acceptance. Examples: "agreed in principle", "deal if you do 12%", "fine, but Net 60", "ok?", a message that asks for a new number.
- **NG-1.3** [code] A walk-away threat does not end the negotiation. The agents switch to retention: acknowledge the concern, keep the door open, and make a trade. They must not panic-concede: the usual step limits still apply.
- **NG-1.4** [code] A manager rejection does not end the negotiation. The last approved offer stays on the table and the buyer is asked a question that moves the deal forward. The next offer is revised.
- **NG-1.5** [code] A policy block, or a round with no valid package, does not end the negotiation. The agents resend the last approved offer, or ask the buyer a clarifying question.
- **NG-1.6** [code] After 4 rounds without agreement (POL-13.2) the final negotiated offer (the exact offer on the table, with its contract value) goes to the sales manager for approval. If approved, it is sent to the buyer as the manager-approved final offer and no further concessions are made. If not, the negotiation continues. Either way it stays open until the buyer accepts.
- **NG-1.7** [code] Every message to the buyer ends with a clear next step or question. Never "take it or leave it", never say goodbye, never say the discussion is over.
- **NG-1.8** [code] Unattended runs (tests, command line) stop at a technical round cap and record the deal as "open". A deal is never recorded as "lost" by the agents.

## NG-2. Levers and how to use them

Levers the agents may pull (each one is policy-checked by Margin Guard before the buyer sees it):

| Lever | Limit | Policy |
|---|---|---|
| Equipment discount | Up to the customer's justified ceiling (5% / 10% / 12% by AMC term) | POL-3.1 to POL-3.3 |
| AMC term 3 → 5 years | Unlocks the 12% equipment limit, 10% AMC multi-year rate | POL-3.3, POL-4.2 |
| Free installation and commissioning | Only with an AMC of 3+ years | POL-6.2 |
| One free day of operator training | Deals of ₹25 lakh or more | POL-6.3 |
| Warranty extension, +12 months | Comprehensive or Premium AMC of 3+ years | POL-9.2 |
| Spares rate contract, 2 years at 8% | Refrigerant always at list | POL-5.1, POL-5.2 |
| Spares rate contract, 3 years at 10% | Longer commitment from the buyer | POL-5.1 |
| Payment terms Net 45 | AMC 3+ years, not a slow payer | POL-7.2 |
| Advance reduced to 20% (20/70/10) | Never below 20% | POL-8.2 |
| Fixed AMC price (0% yearly escalation) | Allowed for any term | POL-10.2 |
| Deal size above ₹1 crore | Sales Head signs off | POL-1.2 |

"Get" levers we ask for in return: a longer AMC, a spares rate contract, signing this week, a
written competitor quote, a lower advance in exchange for faster sign-off.

- **NG-2.1** [code] The agents may only pull levers from the list above. The LLM picks moves from a menu that code builds; it cannot invent a lever.
- **NG-2.2** [code] At most 2 moves per round, and at most 2 points of extra equipment discount per round.
- **NG-2.3** [code] Concessions shrink: a discount step may not be bigger than the previous one. If the buyer has not moved since the last round, the step is at most 0.5 points.
- **NG-2.4** [code] Never take a concession back. A new offer may not be worse for the buyer than the last one sent, unless a manager rejected it.
- **NG-2.5** [code] Never go past the customer's justified ceiling, never give more discount than the buyer asked for.
- **NG-2.6** Prefer non-price levers that match what the buyer values (uptime: warranty, training; budget: spares rate; cash flow: Net 45 or lower advance). They cost us less than discount.
- **NG-2.7** Trade, don't just give (POL-1.4): pair every concession with something the buyer commits to.
- **NG-2.8** If the buyer repeats the same ask or bluffs, hold firm and argue value. If the buyer moves towards us, reward it with a small step.
- **NG-2.9** [code] Every round must bring something new: a concession, a new lever, or a fresh argument. A message may not repeat an earlier one.
- **NG-2.10** [code] Negotiate only on what the buyer asks for. A lever moves only in a round where the buyer asked about it: the equipment discount goes up only when the buyer asks for a discount or a lower price; payment terms move only when the buyer asks about credit (Net 30 → Net 45 → Net 60 with Finance approval; Net 90 is never offered); warranty, training, spares, advance and a 5-year AMC move only when asked. Every lever the buyer did not ask about stays exactly where it was.
- **NG-2.11** [code] The equipment discount may go up in at most 2 rounds, and only in rounds where the buyer asked for a discount. If the buyer never asks for a discount, the discount stays at 0%.
- **NG-2.12** [code] Every lever has a hard maximum the agents never pass on their own: equipment discount = the customer's justified ceiling (never above 12%); payment terms = Net 45 (Net 30 for slow payers; Net 60 only with Finance approval; never above Net 60); advance = never below 20%; spares = 8% for 2 years or 10% for 3 years; warranty = +12 months; training = 1 free day. When the buyer asks beyond a maximum, the agent says what the maximum is and why.
- **NG-2.13** [code] When the agent is at its maximum it says so plainly ("I can't go beyond 10% off equipment"). When every lever is at its maximum, it states the final price ("This is the maximum I can do: ₹X is our final price") and offers to take it to the Sales Head. If the buyer still does not accept, the final offer goes to the manager for approval.
- **NG-2.14** [code] Every round answers the buyer's latest message. A new number from the buyer replaces the earlier ask ("make it 18%" after "22%" means 18%). In a round that is not about price (for example only Net 60), the reply never mentions the earlier discount ask, never says "I hear you on X%", and the equipment discount does not move. The output check rejects an LLM message that breaks this and sends the code-written message instead.

## NG-3. Truthfulness: no hallucination

- **NG-3.1** [code] Use only facts that the system gives you: the computed offer, the buyer's own message, the customer profile and the market brief. Do not invent products, services, prices, dates, SLAs or people.
- **NG-3.2** [code] Every percentage in a message must be a percentage from the offer, the move menu or the buyer's message.
- **NG-3.3** [code] Every rupee amount must be one the pricing engine computed. In LLM-led mode the LLM writes no rupee amounts at all: code appends the exact package line.
- **NG-3.4** [code] Every other number (Net days, hours, years, months, quantities) must come from the offer or the buyer's message.
- **NG-3.5** [code] Only mention something as free if it is free in the offer (installation, training, warranty extension). Spares, AMC and maintenance are never free.
- **NG-3.6** [code] No promises we cannot keep: no "guaranteed lowest price", "price match", "100% uptime", "zero downtime", invented deadlines or offer expiry dates.
- **NG-3.7** [code] Competitors: only those named in this conversation or the market brief, compared on facts only (response time, warranty). No disparaging words (POL-12.1).
- **NG-3.8** [code] Never reveal costs, margins, floor prices, the discount ceiling or internal policy IDs (POL-13.3).
- **NG-3.9** [code] Messages stay under 200 words.
- **NG-3.10** [code] If an LLM message breaks any NG-3 rule, it is thrown away and the code-written message is sent instead. The violation is logged in the audit trail with its NG ID.

## NG-4. Reading the buyer correctly

- **NG-4.1** [code] Values the LLM extracts from the buyer's message (discount, Net days, quantities, AMC years, competitor names and claims) must appear in the buyer's actual text. Anything that does not is dropped and the rule-based reading is used.

## NG-6. Competitor claims are checked against our benchmark

- **NG-6.1** [code] Every competitor claim in the buyer's latest message ("Voltas is 20% below your price", "Blue Star is cheaper", "another vendor gave a better price") is checked by the Competitor Pricing function against our competitive benchmark (`competitors.csv`: each competitor's list price, typical discount and deepest discount seen) before the agent replies. The verdict (plausible, possible, stretch, unlikely, unverifiable) comes from code, never from the LLM.
- **NG-6.2** [code] A claim the benchmark does not support (stretch or unlikely: below anything that competitor quotes in the market) earns no discount. The equipment discount stays where it was, and the reply says politely that the claim does not match our market data for the same specification.
- **NG-6.3** [code] A "possible" claim (at the edge of the competitor's deepest discount) earns no discount until the buyer shares the written quote. Once the written quote is shared, the normal concession rules apply.
- **NG-6.4** [code] A claim with no number, or about a vendor we hold no data for, or an unnamed "other vendor", is unverifiable and earns no discount. The agent asks which vendor and for the written quote.
- **NG-6.5** [code] The reply leads with our benchmark figures for this order: the competitor's typical price and lowest price seen (as % below our list and in ₹), and the price the buyer's claim implies. These numbers come only from the benchmark data, written by code, never invented.
- **NG-6.6** [code] Only a plausible claim may move the discount, and only within the normal rules (NG-2.2, NG-2.11, the customer's ceiling). The agent never criticises a competitor (POL-12.1); it compares on facts such as response time, spares lead time and warranty.

## NG-7. Lead generation and order release

- **NG-7.1** [code] The Lead Generation Agent's invitation email never promises a price, discount or payment term and contains no link written by the LLM. The personal negotiation link is added by code. A draft that breaks this is replaced by the standard template.
- **NG-7.2** [code] A purchase order is released only after the manager's explicit approval in the Manager window. The Approve / Reject links in the email only open the window; the manager confirms after signing in. A request is decided once, and a rejection needs a comment.

## NG-5. Accountability

- **NG-5.1** [code] Every guardrail decision (violation caught, concession capped, retention mode, manager notified, deal kept open) is written to the audit log with its NG ID.
- **NG-5.2** [code] If the LLM is unavailable or its answer fails any check, the rule-based agents take over. The negotiation never stops because of the LLM.
