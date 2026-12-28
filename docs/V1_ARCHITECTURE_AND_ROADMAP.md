<!-- Extracted from docs/Dual-Key Protocol v1.0 Strategy.pdf -->

Dual-Key Protocol v1.0 Architecture and 
Long-Term Strategy 
As of December 2026, the clearest uncrowded white space for Dual-Key Protocol (Obsidian 
Codex + Aegis Seal) is neither faster AI-to-AI communication nor another monolithic portable 
memory vault—both are already contested by well-funded standards—but a user-owned, 
model-agnostic Programmable Selective Disclosure layer for AI sessions and cognitive 
artifacts ("PGP and tiered view keys for AI"). No shipping protocol or open-source stack in late 
2026 combines compartmentalized AEAD-encrypted AI reasoning artifacts, offline-attenuable 
view keys (Aegis Sub-Seals), optional symbolic token compression (Obsidian Codex), and a 
zero-leak local Model Context Protocol (MCP) gatekeeper. 
For a solo developer competing without enterprise sales teams or proprietary frontier weights, 
the winning path is a tight two-stage sequence: ship Wedge A (Programmable Selective 
Disclosure — Tiered View Keys for AI Work Sessions) for v1.0, then expand into Wedge B 
(Split-Horizon Auditable Privacy) for v2.0 ahead of the 2 December 2027 EU AI Act Annex III 
high-risk logging deadline and active enforcement of South Africa's POPIA Sections 19 and 71 
1 
. At the same time, v1.0 must correct a structural assumption in your current prototype: 
Obsidian Codex is not a cryptographic confidentiality boundary. Because BabelTele-style 
compressed representations transfer across LLM families without specialized training in 
published benchmarks 
5 
, real confidentiality must move strictly into an upgraded Aegis Seal v2 built on Argon2id + 
hierarchical HKDF-SHA256 compartment keys + per-compartment AES-256-GCM, paired 
with Eclipse Biscuit tokens for gatekeeper-enforced expiry and turn caps, a SQLite WAL 
(BEGIN IMMEDIATE, synchronous=FULL) replay and revocation ledger, and a thin local 
Python MCP v2 Front Door 
7 
. 
One calibration caveat governs this entire blueprint: while each cryptographic primitive, MCP 
client configuration, regulatory date, and unit price below is grounded in late-2026 
specifications, research papers, and deterministic simulations, no independent production 
benchmark yet evaluates this combined selective-disclosure stack end to end. Section 4 defines 
a concrete 490-call empirical verification suite modeled at $0.44 total off-peak on 
DeepSeek-V4.1-Flash-1214 (plus $0.00 cross-tokenizer checks via local weights and free 
Claude and Gemini counting APIs), preserving roughly $3.56 of your $4.00 indie budget 
10 
. 

1. Late-2026 White-Space and Competitor Audit 
Between 2025 and December 2026, four adjacent infrastructure layers matured quickly. Auditing 
what each layer actually solves—and where its security guarantees stop—prevents you from 
rebuilding solved plumbing while isolating the exact gap Dual-Key Protocol can occupy. 
Cryptographic Agent Capability and Delegation Tokens 
Runtime authorization for AI agents has coalesced around public-key, offline-attenuable 
delegation chains rather than static bearer tokens. The leading specification is the Agent 
Identity Protocol (AIP) (draft-prakash-aip-02, October 2026; arXiv:2603.24775), which 
standardizes verifiable multi-hop delegation across MCP (X-AIP-Token header) and A2A 
(aip_identity in Agent Cards and aip_token in task metadata) using Eclipse Biscuit tokens 
14 
. Governed by the Eclipse Foundation under Apache-2.0—with Rust biscuit-auth 6.0 released 
in July 2025 and Python bindings biscuit-python 0.4.0 shipping prebuilt Windows 
cp312-win_amd64 wheels on PyPI—Biscuit pairs Ed25519-signed append-only blocks with 
Datalog policies to enforce monotonic scope narrowing, bounded delegation depth, and budget 
ceilings offline 
7 
. Crucially, however, Biscuit has no encryption mode: it proves what a caller may invoke, not 
who can decrypt an AI transcript, and the AIP specification explicitly warns verifiers not to 
conflate token ceiling checks with live spend enforcement 
14 
. 
Alternative token formats carry sharper trade-offs for multi-party AI workflows. The Agentic 
Control Plane's ADCS (April 2026) offers a simpler JSON-first sister spec to AIP featuring 
immutable originSub accountability and set-intersection narrowing 
19 
. Macaroons (pymacaroons 0.13.0) depend on HMAC shared secrets—meaning every verifier 
holds the signing key and can forge tokens—alongside flat caveat logic and incompatible 
serialization across C, Python, and Go implementations 
15 
. UCAN supports public-key delegation chains but inherits DID complexity, suffers quadratic 
token bloat from nested JWTs, and lacks an expressive policy language 
15 
. Meanwhile, MCP's 2026-07-28 authorization profile standardizes OAuth 2.1 with RFC 9728 
Protected Resource Metadata, RFC 8707 Resource Indicators, and Client ID Metadata 
Documents (deprecating Dynamic Client Registration), yet real-world deployment lags: 

Prakash's 2026 AIP preprint cites a 2025 Knostic security scan of roughly 2,000 MCP servers 
where none enforced authentication 
16 
. Standard JWTs also remain immutable after signing, preventing delegatees from attenuating 
scope without breaking the original signature chain 
15 
. 
For selective attribute disclosure, SD-JWT (IETF RFC 9901, November 2025) standardized 
revealing individual JSON claims via salted SHA-256 digests ([salt, claim_name, claim_value] 
base64url-encoded and separated by ~) combined with holder Key Binding JWTs (KB-JWT) 
22 
. SD-JWT VC (at draft-19 in August 2026) already ships in production for EU Digital Identity 
(EUDI) Wallets under eIDAS 2.0 (ARF v3.0.0, July 2026), and Cisco's SD-Card draft 
(draft-nandakumar-agent-sd-jwt-02, February 2026) adapts SD-JWT to hide sensitive A2A 
Agent Card metadata during discovery 
24 
. Even so, SD-JWT is a signed credential presentation format rather than an encryption 
container: disclosure granularity must be frozen at issuance, and once a holder sends a 
Disclosure, the underlying claim is revealed in plaintext 
25 
. 
Split-Horizon Dual-Key Security and Anti-Neuralese Governance 
The closest academic neighbor to Dual-Key Protocol is ActiveSecHarness (arXiv:2611.13960, 
November 2026), a neurosymbolic reference-monitor architecture for agentic coding harnesses 
centered on Separation of Intelligence and Authority 
28 
. ActiveSecHarness pairs Macaroon-inspired capability rings, a product taint lattice (trust × 
sensitivity) with a WorkspaceProvenanceLedger, and deterministic Ring-0 OS guards. In the 
authors' benchmark evaluations (252 single-step fixtures and 24 multi-step kill-chain 
trajectories), Ring-0 enforcement achieved a 1.000 Attack Block Rate and 0.000 False 
Positive Rate in multi-step kill chains at 31.5 µs median single-step decision latency—4,517× 
faster than a local qwen3:4b LLM-as-a-judge, which blocked 98.3% of benign engineering work 
at 142.3 ms 
29 
. 

Most relevant to your roadmap is ActiveSecHarness's Split-Horizon Audit Log: it separates a 
Ring 0 Signing Key (signing live telemetry headers) from an external Forensic Decryption 
Key (inaccessible to workspace agents), sealing per-entry diagnostic arguments and file paths 
with HKDF-HMAC-SHA256 subkeys and Encrypt-then-MAC AEAD (binding the Tier-1 log 
header as Associated Data) inside a 0o600 vault opened with O_NOFOLLOW 
29 
. (Note that Appendix A.5, containing the preprint's lower-level formal proofs, was unavailable in 
the accessed text 
29 
.) ActiveSecHarness protects OS-level harness telemetry from injected workspace agents, but it 
does not provide user-facing tiered view keys for sharing selectively redacted AI reasoning or 
deliverables with third parties. 
In parallel, late-2026 AI governance turned sharply against opaque model reasoning 
("neuralese"). Microsoft AI's draft Humanist AI Code of Conduct (14 September 2026) barred its 
own MAI models from concealing reasoning or communicating in neuralese; Satya Nadella's 10 
October 2026 essay called chain-of-thought transparency "a non-negotiable"; and Brad Smith's 
8 December 2026 AI Safety Can't Wait white paper lobbied for H1 2027 legislation prohibiting 
frontier developers from deploying models whose reasoning is unintelligible to humans 
31 
. Concurrently, Anthropic's Claude Opus 5.5 (September 2026) and Claude Opus 5.6 / Sonnet 
5.6 (21 December 2026) enforce always-on adaptive thinking and run automated classifiers that 
refuse or reroute cryptanalysis and reasoning_extraction prompts 
33 
. Positioning a tool as "hiding AI thoughts from monitors" invites both classifier refusals and 
2027 regulatory friction; positioning encryption strictly as owner-controlled at-rest and 
in-transit artifact security with auditable view keys stays squarely on the right side of both. 
Portable Private AI Memory and Transcript Tools 
Demand for local, user-owned AI history accelerated after Meta acquired Limitless (maker of 
Rewind AI) on 5 December 2025 and shut down local screen and audio capture on 19 
December 2025 
37 
. Across late 2026, existing tools fall into four distinct clusters, none of which deliver 
programmable view keys for AI sessions. 
At the protocol layer, ApertoMemory (draft-ferro-apertomemory-02, 22 July 2026) proposes a 
canonical, client-side-encrypted portable AI memory format using deterministic CBOR, 
COSE_Sign1 (EdDSA), COSE_Encrypt0 (AES-256-GCM), Argon2id (m=64 MiB, t=3, p=4), 
scope-based KEKs wrapping per-object DEKs, envelope AAD binding, custody records, and 
cryptographic erasure 

39 
. Critically, draft-02 explicitly lacks tiered view keys, lacks per-field selective disclosure 
(content, tags, and timestamps are encrypted together as a single blob), and lacks symbolic 
compression (UTF-8 text only) 
40 
. Independent market scans note that no encrypted portable vault standard has yet won broad 
adoption 
41 
. Its closest governance peer, the Open Continuity Protocol (OCP 0.4 Working Draft, 15 
August 2026), defines Portable AI History around evidence separation, purpose-bound 
minimization, no silent write-back, and honest assurance—explicitly acknowledging that no 
protocol can guarantee a recipient honors retention or deletion rules after receiving plaintext 
42 
. 
At the local capture and memory-layer tier, Screenpipe (YC-backed, source-available 
commercial license; free personal tier, paid plans from $21/month per vendor listings) and free 
local alternatives such as LUCI capture 24/7 desktop screen and audio history on-device with 
an MCP interface and optional at-rest encryption, while Windows 11 Recall relies on VBS 
enclaves on Copilot+ PCs and MemX runs server-side cloud KMS (explicitly not 
zero-knowledge) 
37 
. Screenpipe's product analytics default to enabled, and its optional cloud AI gateway routes 
context off-device 
44 
. Mem0 and OpenMemory MCP deliver self-hosted Docker and MCP vector-graph memory 
recall without user-controlled selective-disclosure view keys 
45 
. ChainMemory anchors SHA-256 hashes and encrypted project states on-chain alongside a 
"Blind Vault" and "Level 2 selective disclosure audit," but requires paying AIC network gas fees 
for every write and permanently stores encrypted bytes on-chain 
48 
. 
Finally, two smaller security tools merit explicit boundary notes. Public technical evidence for 
PrivacyPal is minimal as of December 2026: startup directories and Miami tech coverage 
(September–December 2026) describe it only briefly as an early-stage "on-device security layer 

for AI," with no published cryptographic specification or selective-disclosure view-key standard 
found 
50 
. NoxKey (open source, macOS-only) demonstrates an outstanding local MCP secret-isolation 
pattern—storing API credentials in macOS Keychain behind Touch ID, returning one-shot 
self-deleting shell handoffs so raw secrets never enter chat transcripts, and exporting E2E 
.noxkey share files 
52 
—but targets developer secrets management rather than selective disclosure of AI transcripts 
and reasoning. 
 
Brutal Honesty: What Is Solved vs. Where True Confidentiality Lives 
Do not rebuild A2A v1.0 inter-agent transport 
53 


, MCP tool wiring 
8 
, generic OAuth/Biscuit tool authorization 
15 
, OS-level bash sandboxing 
29 
, ambient desktop capture 
44 
, or standalone prompt compressors like LLMLingua/BabelTele 
5 
. Those layers are solved. 
Just as critical is enforcing a clean security boundary inside your own architecture: Obsidian 
Codex is semantic compression and UI opacity, NOT cryptographic confidentiality. In the 
June 2026 BabelTele preprint (arXiv:2606.19857), readability-relaxed symbolic representations 
degraded human surface readability (Dale-Chall score 16.70, 80.19% difficult-word ratio) while 
cutting 40%–72.1% of tokens across tested tasks—yet transferred reliably across different 
model families without specialized training 
5 
. Consequently, if a raw Obsidian Codex transcript leaks, any third party with a capable LLM 
can approximate or back-translate its semantic content without Share B. 
Real cryptographic confidentiality belongs strictly to Aegis Seal v2—encrypting structured 
session compartments at rest and in transit with AES-256-GCM under one-way HKDF-derived 
keys 
10 
. Under this separation, Obsidian Codex becomes an optional Context-Compression and 
Default-Opaque UI Mode that trims 40%–50%+ of token overhead during live reasoning while 
keeping casual screen views compact 
5 
, whereas Aegis Seal v2 delivers verifiable 256-bit selective disclosure. 
2. Strategic Direction Selection: Winning Wedge and 
Expansion Sequence 
Evaluating all three strategic directions against late-2026 competitive crowding, regulatory 
enforcement dates, and solo-developer distribution constraints exposes a clear winning 
sequence—and a clear trap to avoid. 
 

Evaluation Axis 
Direction A: 
Programmable 
Selective 
Disclosure ("PGP / 
View Keys for AI") 
Direction B: 
Split-Horizon 
Auditable Privacy 
(EU AI Act / POPIA 
Compliance) 
Direction C: 
Portable 
Encrypted Intent & 
Context Compiler 
Core Value 
Proposition 
Seal AI sessions 
into isolated 
compartments; mint 
expiring, redacted, 
non-escalatable 
view keys for 
clients, peers, or 
yourself. 
Tamper-evident 
private agent logs 
separating active 
agent custody from 
forensic or 
compliance audit 
decryption 
29 
. 
Carry a single 
private personal 
brain-spec across 
DeepSeek, Claude, 
and Gemini without 
vendor lock-in. 
Competitive 
Crowding (Dec 
2026) 
Low / Unoccupied. 
No shipping tool 
combines 
per-compartment 
AEAD view keys 
with local MCP 
secret isolation. 
Low-to-Medium. 
ActiveSecHarness 
(Nov 2026) is an 
academic preprint 
29 
; compliance tooling 
remains 
fragmented. 
High / 
Commoditizing. 
Replit and Google 
Antigravity ship 
native Claude Code 
migration (Dec 
2026); 
ApertoMemory and 
OCP 0.4 chase 
memory portability 
42 
. 

Regulatory & 
Market Timing 
Immediate. 
Developers and 
consultants face 
this daily in Kilo 
Code, Claude 
Code, and 
Antigravity. 
Staged. SA POPIA 
Sec. 19/71 is 
enforceable today 
(fines up to R10M) 
3 
; EU AI Act Art. 12 
Annex III logging 
was deferred to 2 
Dec 2027 under 
Reg (EU) 
2026/1744 
1 
. 
Weak Urgency. 
Cloud inference still 
sees decrypted 
prompts at runtime, 
limiting encryption 
value to at-rest 
sync. 
Solo-Dev 
Distribution 
Friction 
Low. Local-first 
open-source CLI + 
MCP server; zero 
procurement; 
developers audit 
code and run locally 
in minutes. 
High for v1.0. 
Regulated 
enterprises require 
vendor audits, 
SLAs, DPAs, and 
legal assurances 
that stall indie 
launches. 
Medium. 
Continuous 
prompt-drift 
maintenance across 
every model release 
(e.g., Opus 5.5 → 
5.6, Gemini 4 
Neon). 
Defensibility & 
Moat 
High. 
Compartmentalized 
vault spec + 
sub-seal workflow + 
clean MCP 
ergonomics create 
Very High (as 
v2.0). Built directly 
atop Direction A's 
compartment crypto 
and hash-chained 
audit logs. 
Low. Native 
SKILL.md / 
AGENTS.md 
importers steadily 
absorb standalone 
compilers 

a sticky local 
standard. 
55 
. 
Why Direction C Is a Commodity Trap 
Direction C (Portable Encrypted Intent Compiler) directly mirrors the prompting gap, yet it is the 
weakest strategic wedge in late 2026. Strategically, major agent workspaces—including Replit 
and Google Antigravity—already ship native migration tools from Claude Code, while portable 
SKILL.md and AGENTS.md conventions standardize cross-tool behavioral instructions natively 
54 
. Cryptographically, encrypting your preferences on disk does not stop DeepSeek, Claude, or 
Gemini from reading them in plaintext once injected into an API call, pushing you into a feature 
race with ApertoMemory and OpenMemory over plain at-rest synchronization 
40 
. 
Why Direction B Should Anchor v2.0 Rather Than v1.0 
Direction B (Split-Horizon Auditable Privacy) holds the largest eventual enterprise monetization 
upside, backed by two active legal regimes. In South Africa, POPIA is enforceable today with 
administrative fines up to R10 million; the Information Regulator reported 1,947 security 
compromises between April and 13 November 2025 (284 per month vs. 198 per month in 
2024/25, a 40% monthly-rate jump) alongside mandatory eServices breach reporting 
3 
. POPIA Section 71(1) prohibits solely automated decisions with legal or substantial effects 
unless a Section 71(2) exception applies and Section 71(3) safeguards provide "sufficient 
information about the underlying logic" so data subjects can make representations—making 
reconstructible AI evidence trails essential 
4 
. Sections 19–21 mandate safeguards and operator contracts, Section 72 restricts transborder 
transfers, and financial-sector Joint Standard 2 of 2024 plus Joint Notice 2 of 2026 (effective 
1 September 2026) enforce strict AI/IT inventories and cyber-incident reporting 
3 
. 
In the European Union, Article 50 transparency duties entered application on 2 August 2026 
(with the Article 50(2) legacy content-marking grace period closing 2 December 2026), whereas 
the Digital Omnibus on AI (Regulation (EU) 2026/1744, published 24 July 2026 and in force 

27 July 2026) deferred standalone Annex III high-risk rules—including Article 12 automatic 
event logging and Article 14 human oversight—to 2 December 2027, and Annex I 
product-embedded high-risk rules to 2 August 2028 
1 
. Leading with "enterprise compliance" on day one saddles a solo builder with legal procurement 
and liability expectations (as OCP 0.4 stresses, a technical format alone never confers statutory 
compliance) 
42 
. Instead, that 11-month runway to December 2027 lets you harden the cryptographic primitives 
in developer hands first. 
Recommended Sequence: Wedge A (v1.0) → Expansion B (v2.0) 
1. v1.0 Wedge — Programmable Selective Disclosure ("View Keys for AI Work"): 
Target freelance security engineers, independent consultants, and technical leads using 
Kilo Code, Claude Code, and Google Antigravity. Their daily pain is immediate: they run 
sensitive client engagements inside AI coding agents, want local records 
compartmentalized so raw PII and internal notes stay isolated, and want to hand a client 
or collaborator an attenuated Aegis Sub-Seal (for instance, 1-hour access to 
summary_public and redacted_diff only) without exposing raw transcripts or the master 
key 
2. 10 
3. . 
4. v2.0 Expansion — Split-Horizon Audit & Evidence Pack: Once v1.0 proves developer 
traction, layer hash-chained append-only audit logs, split-custody keys separating the 
active agent's signing key from an offline compliance officer's forensic decryption key 
(following ActiveSecHarness's split-horizon custody pattern) 
5. 29 
6. , and structured POPIA Section 71(3) / EU AI Act Article 12 export packs ahead of 
December 2027 
7. 2 
8. . 
3. Upgrading Aegis Seal Cryptography for Attenuated 
Sub-Seals 
Your current prototype protects a single JSON file (aegis_seal.sealed.json) with scrypt + 
AES-256-GCM holding Share B of a Shamir (2,2) GF(257) split key. That design enforces a 
binary single-owner unlock, but it cannot mint weaker, non-escalatable sub-seals for a client or 
auditor because all session content sits behind a single monolithic secret. 

Comparing Cryptographic Primitives for Attenuated Sub-Seals 
A frequent architectural mistake is asking one cryptographic primitive to handle both capability 
attenuation and compartmentalized confidentiality. Each primitive solves a distinct layer: 
 
Cryptographi
c Primitive 
Offline 
Attenuation? 
Per-Compart
ment 
Confidentialit
y? 
Python 
Maturity (Dec 
2026) 
Exact Role in 
Aegis Seal v2 
Eclipse 
Biscuit 
(biscuit-python 
0.4.0) 
7 
Yes 
(Cryptographi
c). Ed25519 
append-only 
blocks + 
Datalog rules 
cannot be 
widened 
15 
. 
No. Biscuit has 
no encrypted 
mode; facts 
are visible to 
any holder 
18 
. 
Production-re
ady. 
Apache-2.0, 
Eclipse 
Foundation, 
prebuilt 
Windows 
cp312-win_am
d64 wheel 
7 
. 
Policy & 
Capability 
Envelope for 
Gatekeeper-m
ediated 
sub-seals 
(exp, 
max_turns, 
compartments
, jti). 
HKDF-SHA25
6 Tree 
(Cryptree) + 
AES-256-GCM 
10 
Yes (One-Way 
Branching). 
Child K_comp 
cannot invert 
to K_epoch, 
K_master, or 
sibling 
compartments 
10 
Yes (256-bit 
AEAD). 
Independent 
256-bit key + 
12B nonce + 
16B tag + 
canonical AAD 
per 
compartment 
10 
Gold 
standard. 
Native 
cryptography 
library 
(OpenSSL-bac
ked, zero 
custom 
crypto). 
Core 
Confidentialit
y Engine 
isolating 
meta_audit, 
summary_pub
lic, 
redacted_diff, 
full_reasoning, 
and 
raw_pii_vault. 

. . 
Shamir (k,n) 
over GF(256) / 
SLIP-0039 
(shamir-mnem
onic 0.3.0) 
62 
No. Threshold 
reconstruction 
is 
all-or-nothing 
once k shares 
meet; cannot 
narrow scopes. 
Information-th
eoretic for split 
custody (< k 
shares leak 
zero bits) 
63 
. 
Mature 
reference. 
Trezor MIT 
package 0.3.0 
(lacks 
side-channel 
hardening; run 
strictly offline) 
62 
. 
Zero-Backdoo
r Master Key 
Recovery 
(2-of-3 offline 
mnemonic 
shares) plus 
optional full 
256-bit 
dual-presence 
split. 
The Aegis Seal v2 Hybrid Design 
Combine HKDF-SHA256 Compartmentalized AEAD (for non-escalatable confidentiality 
isolation) with Eclipse Biscuit (for cryptographically attenuable policy governance), rooted in an 
Argon2id master vault. 

 
Our verification prototype (AESGCM + HKDF-SHA256) confirmed the core derivation and 
binding mechanics 
10 
. From a 256-bit K_master, the vault derives K_session = HKDF(K_master, "session:" + sid), 
K_epoch = HKDF(K_session, "epoch:" + str(turn // 10)), and five independent compartment 
keys K_comp = HKDF(K_epoch, "comp:" + name) 
10 
. Each compartment is sealed independently with AES-256-GCM (28 bytes total overhead: 
12-byte random nonce plus 16-byte authentication tag) using canonical sorted JSON as 
Associated Data ({"comp", "sid", "sym_sha256", "turn", "v": 2}) 
10 
. Binding sym_sha256—the SHA-256 digest of the turn's Obsidian Codex 
payload—cryptographically couples the symbolic turn to its English compartments so swapping 
"turn":4 to "turn":5 immediately fails GCM authentication 
10 


. 
For at-rest master seal protection, upgrade from scrypt to Argon2id (RFC 9106). Per the 
OWASP Password Storage Cheat Sheet (re-checked December 2026), Argon2id is the 
preferred KDF over scrypt because it tunes memory and iterations independently and avoids 
the cache-timing side channels created by scrypt's data-dependent memory access 
65 
. In independent 2026 developer benchmarks comparing OWASP minimums (m=19 MiB, t=2, 
p=1 vs. scrypt N=2^17, r=8, p=1 at 128 MiB), Argon2id also ran roughly 6× to 13× faster 
67 
. Configure new Aegis v2 master seals with Argon2id (m=64 MiB, t=3, p=4, 16-byte CSPRNG 
salt, 32-byte key)—matching RFC 9106's constrained-system safe default and ApertoMemory 
draft-02 while staying comfortably under OWASP's 1-second verification ceiling 
40 
—and keep a legacy read-only scrypt (N=2^17, r=8, p=1, 128 MiB) loader solely to migrate 
existing v0.1 files 
66 
. 
To serve both offline sharing and strictly time-bounded access without false promises, Aegis 
Seal v2 should support two clean sub-seal modes. Mode 1 (Offline View-Key Bundle) 
packages only the derived K_comp keys for pre-redacted compartments (such as meta_audit, 
summary_public, and redacted_diff), signed by the owner's Ed25519 identity key and 
optionally passphrase-wrapped; it works fully offline with zero reliance on a live gatekeeper. 
Mode 2 (Gatekeeper-Mediated Capability Sub-Seal) issues an Ed25519-signed 
biscuit-python 0.4.0 token carrying session_id, allowed_compartments, exp_utc, max_turns, 
and jti 
7 
; because raw K_comp bytes never leave the owner's machine, the Gatekeeper enforces 
Datalog checks and SQLite state before decrypting and returning authorized text. 
Honest Threat-Model Separation: Crypto-Enforced vs. Policy-Enforced 
Document this exact boundary clearly in v1.0 so users know which guarantees rest on 
cryptography and which depend on a live gatekeeper: 
 
Constraint / 
Feature 
Enforcement 
Mechanism Survives 
Compromised 
Critical 
Implementation 
Requirement 

Local Code / 
Offline Attacker? 
Compartment 
Isolation (Client 
cannot read 
full_reasoning or 
raw_pii_vault) 
Cryptographic 
(one-way 
HKDF-SHA256 + 
independent 
AES-256-GCM 
keys) 
10 
Yes. 
Computationally 
infeasible without 
K_master or target 
K_comp. 
PII redaction must 
execute at seal 
time before 
encrypting 
summary_public / 
redacted_diff, 
never after 
releasing a raw key. 
Tamper & Splice 
Resistance (Turn, 
session, and digest 
binding) 
Cryptographic 
(AES-256-GCM 
canonical AAD + 
Ed25519 signature) 
10 
Yes. Any byte 
modification in AAD 
or ciphertext fails 
closed. 
Bind v, sid, turn, 
comp, and 
sym_sha256 in 
canonical sorted 
AAD 
10 
. 
Non-Escalatable 
Attenuation 
(Delegatee cannot 
widen a Biscuit 
sub-seal) 
Cryptographic 
(Ed25519 
append-only Biscuit 
blocks + Datalog 
authorizer) 
15 
Yes (against 
forgery; verifier 
must run the Biscuit 
authorizer). 
Supply ambient 
time and turn facts 
from the verifier and 
reject widening 
blocks 
14 

. 
1-Hour Expiry & 
Turn Limits 
Gatekeeper-Enforc
ed (SQLite WAL 
counter + 
monotonic clock 
check) 
9 
Mode 2 
(Gatekeeper): Yes. 
Mode 1 (Offline): 
Advisory 
only—once 
decrypted offline, a 
recipient can copy 
plaintext 
42 
. 
Label Mode 1 offline 
view keys honestly 
as 
confidentiality-scop
ed, not DRM; use 
Mode 2 when strict 
expiry or turn caps 
matter. 
English Anti-Leak 
Guard (During 
locked Obsidian 
Codex turns) 
Deterministic 
Heuristic Filter 
(outside LLM) 
No (operational 
guardrail rather than 
cryptography). 
Pair with at-rest 
AEAD sealing so 
disk leaks never 
expose plaintext. 
Persistent SQLite Replay Protection, Revocation, and Zero-Backdoor 
Recovery 
To close the prototype's in-memory replay gap across restarts and concurrent local MCP clients 
(such as Kilo Code and Claude Desktop running simultaneously), persist gatekeeper state in a 
dedicated local SQLite ledger (0o600 permissions on POSIX / restricted per-user ACL on 
Windows) built around five hardened controls 
9 
: 
1. Crash-Safe WAL and Serialized Admission: Configure every connection with 
PRAGMA journal_mode=WAL;, PRAGMA synchronous=FULL;, PRAGMA 
foreign_keys=ON;, and PRAGMA busy_timeout=5000; 
2. 9 

3. . Wrap every unlock check, nonce consumption, turn increment, and revocation lookup 
inside one BEGIN IMMEDIATE transaction so concurrent local processes serialize 
cleanly and committed state survives crashes or power loss 
4. 9 
5. . 
6. Nonce / JTI Ledger and Monotonic Turn Counter: Record seal_id, unique jti, 
turns_used, max_turns, last_turn_index, and exp_utc. Fail closed if a single-use jti was 
already redeemed, if turns_used >= max_turns, or if turn_index <= last_turn_index on 
monotonic streams. 
7. Clock-Rollback High-Water Mark: Maintain a single-row clock_state(high_water_utc) 
updated inside each BEGIN IMMEDIATE transaction. If now_utc < high_water_utc - 
60 (a backward wall-clock jump exceeding 60 seconds of NTP skew tolerance), fail 
closed with ERR_CLOCK_ROLLBACK to block clock-reset expiry bypasses. 
8. Local Revocation Ledger: Store revoked seal_id hashes and Biscuit revocation IDs in 
a revoked_seals table checked inside the same BEGIN IMMEDIATE transaction, 
backed by an immediate dualkey revoke <seal_id> CLI command. 
9. Zero-Backdoor Recovery via Offline SLIP-0039: Never add cloud key escrow or 
recovery backdoors. Offer an optional offline shamir-mnemonic (SLIP-0039, v0.3.0+) 
workflow during dualkey init that splits the 256-bit K_master over GF(256) into 2-of-3 
human-readable 1024-word mnemonic shares 
10. 62 
11. . Storing Share 1 and Share 2 on paper or metal in separate physical locations and 
Share 3 in an offline password manager allows full recovery if the Argon2id passphrase 
is lost, while any single stolen share reveals zero bits 
12. 63 
13. . Because Trezor's shamir-mnemonic repository explicitly cautions that its Python 
reference implementation lacks side-channel hardening 
14. 64 
15. , restrict dualkey recovery-split and dualkey recovery-restore strictly to standalone 
local CLI commands (never exposed via MCP), wipe mutable bytearray buffers 
immediately after use, and refuse to emit shares to non-TTY piped stdout. 
4. Local MCP Front Door and Empirical Verification 
Protocol 
Wrapping the gatekeeper in a local Python MCP server turns Dual-Key Protocol into a daily 
driver across Kilo Code, Claude, and Google Antigravity while guaranteeing that passphrases 
and key bytes remain isolated from LLM context windows and client logs. 

Python MCP Server Architecture and Out-of-Band Secret Isolation 
Build the Front Door on the official mcp Python SDK v2.3.0+ (pip install "mcp[cli]" or uv add 
"mcp[cli]", Python 3.11+) using from mcp.server import MCPServer 
8 
. Note that mcp v2.x renamed the legacy FastMCP class to MCPServer, added native support 
for MCP protocol revision 2026-07-28 while retaining backward compatibility with 2024-11-05 
through 2025-11-25 clients, and includes an in-memory Client(mcp) harness for 
zero-subprocess pytest suites 
8 
. Stick to the official SDK rather than standalone FastMCP 4.2.x in v1.0 to minimize 
dependency surface unless you add OAuth gateways or proxying later 
75 
. 
Default strictly to local stdio transport (mcp.run(transport="stdio")), which opens zero listening 
ports and isolates execution to child-process pipes 
75 
. Enforce strict stdio hygiene across the entire package: never write to stdout (any print() call 
corrupts JSON-RPC 2.0 framing), and direct all structured logging exclusively to stderr or an 
owner-only 0o600 log file wrapped with a secret-redacting filter 
80 
. 
To keep passphrases and Share B 100% out of LLM context, never expose a passphrase or 
raw key parameter in any MCP tool schema. Instead, decouple unlocking into a local terminal 
CLI (dualkey unlock --ttl 30m) inspired by late-2026 secret-isolation patterns like NoxKey and 
rts-daemon 
52 
. The CLI prompts via getpass outside chat, unseals aegis_master.sealed.json via Argon2id, 
derives a 32-byte ephemeral unlock key, and writes only that 64-character hex handle into the 
OS credential store (keyring: Windows Credential Manager/DPAPI, macOS Keychain, or Linux 
Secret Service) 
85 
. 
This compact-handle design avoids a major Windows engineering trap documented across 
late-2026 tools (including Google Antigravity, Canva MCP OAuth, Snowflake's Python 
connector, and GitHub Copilot CLI): Windows Credential Manager enforces a hard 

CRED_MAX_CREDENTIAL_BLOB_SIZE = 2,560 bytes (5 × 512 bytes), and Python's 
keyring encodes values as UTF-16LE, capping stored strings at 1,280 characters 
87 
. Writing a full Aegis JSON or Biscuit payload into Windows Credential Manager causes crashes 
or silent JSON truncation 
87 
. Storing only the 64-character hex unlock handle (128 bytes in UTF-16LE, just 5% of the 
Windows ceiling) while keeping sealed Aegis JSON and Biscuit files on disk (0o600) completely 
avoids that failure mode. Whenever the handle is missing or expired, dualkey-mcp returns a 
structured LOCKED_OUT_OF_BAND response instructing the user to run dualkey unlock 
locally—never asking for a password in chat. 
 
Minimal 5-Tool MCP Surface 
Restricting the server to five typed tools minimizes prompt-token overhead and confused-deputy 
attack surface 
21 
: 
1. codex_status() -> dict: Returns lock state (LOCKED / UNLOCKED), remaining TTL, 
active session_id, and registered compartment names—never key bytes or 
passphrases. 
2. codex_seal_turn(session_id: str, symbolic_payload: str, compartments: dict[str, str]) 
-> dict: Validates Plane-0 lexicon compliance when symbolic mode is active, computes 
sym_sha256, derives K_comp via HKDF, seals each compartment with AES-256-GCM 


and canonical AAD into the local vault, and increments the SQLite turn counter. Returns 
only turn_index and public digests. 
3. codex_render_view(session_id: str, turn_index: int, subseal_ref: str | None = None) 
-> dict: Executes a single SQLite BEGIN IMMEDIATE check (revocation, clock rollback, 
expiry, turn cap, and Biscuit Datalog verification), decrypts only authorized 
compartments, and wraps returned text in explicit non-instruction data delimiters to 
mitigate prompt injection from historical logs 
4. 75 
5. . 
6. codex_mint_subseal(session_id: str, compartments: list[str], ttl_minutes: int, 
max_turns: int, mode: Literal["biscuit", "offline_bundle"]) -> dict: Requires an active 
out-of-band unlocked master session; writes the attenuated sub-seal file to disk (0o600) 
and returns only the file path and non-secret receipt metadata—never raw keys or 
tokens into chat context. 
7. codex_revoke_seal(seal_id: str, reason: str = "") -> dict: Atomically records revocation 
inside the SQLite WAL ledger. 
Exact Late-2026 Client Configuration Matrix 
Because Kilo Code, Claude, and Google Antigravity diverge sharply in config paths and JSON 
keys as of December 2026, ship a dualkey mcp-install --client <kilo|claude|antigravity> 
command targeting these verified schemas: 
 
Client (Dec 2026) Config File Path 
Top-Level JSON 
Key & Schema 
Quirks 
Critical Gotchas to 
Handle 
Kilo Code (v2+/v7 
VS Code & CLI) 
56 
Global: 
~/.config/kilo/kilo.js
onc 
 
Project: 
.kilo/kilo.jsonc 
Top-level "mcp" 
(NOT 
"mcpServers"). 
Local entry requires 
"type": "local", 
"command": 
["C:/abs/path/uv.ex
e", "run", ...], 
"environment": {...}, 
"timeout": 30000 
Default local 
timeout is ~10 
s—explicitly set 
30000 ms so 
Argon2id and 
SQLite initialization 
never time out 
96 

95 
. 
. Supports 
{env:VAR} 
substitution 
95 
. 
Claude Code & 
Claude Desktop 
98 
CLI User: 
~/.claude.json 
 
CLI Project: 
.mcp.json 
 
Desktop (Win): 
%APPDATA%\Cla
ude\claude_deskto
p_config.json 
Top-level 
"mcpServers" with 
"command" (string) 
and "args" (array). 
Register cleanly via 
claude mcp add 
--transport stdio 
dualkey -- 
<abs-path> 
99 
. 
Desktop GUI apps 
do not inherit shell 
PATH—always 
write absolute 
executable paths 
100 
. Desktop also 
injects 
claude_desktop_c
onfig.json servers 
into Code-tab 
sessions (issue 
#64464) 
102 
. 
Google Antigravity 
(App v2.43 / CLI 
v1.6) 
Global: 
~/.gemini/config/m
cp_config.json 
(Win: 
Top-level 
"mcpServers" with 
"command", "args", 
"env" (remote uses 
Workspace Trust 
(Restricted Mode) 
blocks 

55 %USERPROFILE
%\.gemini\config\m
cp_config.json) 
 
Workspace: 
.agents/mcp_confi
g.json 
"serverUrl", not 
"url") 
103 
. Register via agy 
mcp add dualkey -- 
<cmd> 
103 
. 
.agents/mcp_confi
g.json until trusted 
55 
, and CLI issue #60 
documented 
project-local 
discovery bugs 
104 
—default to global 
registration. 
Concrete, Low-Cost Verification and Benchmark Protocol 
Part A: $0.00 Cross-Tokenizer Plane-0 Atomicity Audit 
Never estimate Claude or Gemini token counts with tiktoken: each family trains a distinct 
vocabulary, and Anthropic documents that Claude 4.7 and newer models (including Opus 5.6 
and Sonnet 5.6) generate roughly 30% more tokens on prose than Claude 4.6 
12 
. Verify every glyph in obsidian_codex.md at zero dollar cost using three exact probes: 
1. DeepSeek-V4.1-Flash-1214 (Local Exact Inspection — $0.00): Load tokenizer.json 
directly from Hugging Face (deepseek-ai/DeepSeek-V4.1-Flash-1214) or 
deepseek-recipe (static/tokenizers/v41/tokenizer.json, 129,280-token vocabulary) 
2. 109 
3. . Assert both isolated and contextual atomicity for every glyph g: len(tok.encode(g, 
add_special_tokens=False)) == 1 and len(tok.encode(f"x{g}y", 
add_special_tokens=False)) == 3. 
4. Claude Opus 5.6 / Sonnet 5.6 (Free Differential API Probe — $0.00): Call Anthropic's 
free client.messages.count_tokens(model="claude-opus-5-6", ...) endpoint (no billing 
charge, zero Messages quota consumed, separate 5,000–20,000 RPM limit by usage 
tier) 
5. 12 

6. . Because Anthropic notes the returned count is an estimate including framing overhead 
7. 12 
8. , run a 10× repetition delta: compute base = count("A B") and probe = count("A" + (" " 
+ g) * 10 + " B"), accepting g only if (probe - base) / 10 <= 1.1 tokens per symbol 
(catching 2- or 3-byte UTF-8 BPE splits cleanly). 
9. Gemini 4 Neon / 3.8-Flash (Free Differential API Probe — $0.00): Because Google's 
SDK does not ship a local tokenizer for Gemini 4 
10. 107 
11. , call models.countTokens—confirmed in October 2026 by Google AI Developers Forum 
staff to incur $0 charge, operate on the Free Tier without a linked Cloud Billing account, 
and consume zero inference RPM, TPM, or RPD (governed by a separate per-project 
rate limit documented up to 3,000 RPM; verify active project caps in AI Studio) 
12. 13 
13. . Apply the identical 10× repetition delta against Gemini's 256,000-piece SentencePiece 
Unigram model 
14. 106 
15. . 
16. Hard Pruning Gate: Automatically disqualify any glyph exceeding 1 token on any of the 
three target tokenizers, any Plane-1 4-byte UTF-8 character, or any zero-width Unicode 
codepoint 
17. 10 
18. . 
Part B: Evaluating a Weak-vs-Frontier Capability Gate 
Verdict: Do NOT build a capability gate as a security mechanism in v1.0—it is 
counterproductive. Four late-2026 findings converge on this conclusion. First, the June 2026 
BabelTele preprint demonstrated that readability-relaxed symbolic formats transfer across 
distinct model families without specialized training, meaning mid-tier models rapidly learn to 
parse well-formed symbolic rules 
5 
. Second, cheap open-weights models are catching up too rapidly for puzzle gates to last: 
MIT-licensed DeepSeek-V4.1-Flash-1214 ($0.15/$0.60 off-peak) already scores roughly 61.1 
on Terminal-Bench 4.1 per third-party coverage from Eigent AI, rivaling GPT-6.2 Sol 
11 
; any riddle hard enough to stump fast models today expires within months while forcing your 
own daily models to burn extra reasoning tokens—or risking the NEST steganographic 
degradation curve, where even frontier exact-match accuracy dropped to 0% at sequence 
depth 16 in stylized covert-counting tests 

119 
. Third, intentionally cryptic prompting risks tripping Anthropic's cryptanalysis and 
reasoning_extraction classifiers 
34 
and clashes with late-2026 anti-neuralese governance 
31 
. Fourth, Aegis Seal v2's 256-bit HKDF + AES-256-GCM encryption already protects 
confidentiality regardless of an adversary's model intelligence. 
Instead of a security capability gate, run a compact 60-call Minimum Viable Model Floor check 
(measuring syntax compliance across low, medium, and high reasoning effort) paired with a 
mandatory 1214 Regression Guard 
10 
. A December 2026 community regression report on DeepSeek-V4.1-Flash-1214 (Hugging 
Face Discussion #27) documented deterministic structured-output corruption when 
reasoning_effort="none" is combined with short prompts (<28 prompt tokens) and implied 
formatting (corrupting 21 of 25 runs at output slot 6 with \n, #, or <), which fell to 0 of 16 once 
prompt length reached 28 tokens, 0 of 12 with thinking enabled, and 0 of 10 when format 
instructions were stated explicitly 
121 
. Keeping cached Obsidian Codex headers well above 28 tokens with explicit output schemas 
neutralizes this checkpoint regression cleanly. 
Part C: Modeled $0.44 Empirical Verification Budget 
Per DeepSeek's official API pricing documentation, off-peak rates are half of peak rates outside 
weekday peak windows (01:00–04:00 and 06:00–10:00 UTC Monday–Friday, excluding 
Chinese public holidays—equating to outside 03:00–06:00 and 08:00–12:00 SAST weekdays, 
plus all weekend) 
122 
. Using Eigent AI's published DeepSeek-V4.1-Flash-1214 rate sheet ($0.15/1M uncached 
input, $0.003/1M cached input, and $0.60/1M output off-peak) 
11 
, our deterministic cost model estimates the entire 7-suite, 490-call v1.0 benchmark—including 
two offline CASD (Coding-Agent Skill Distillation) telemetry passes (arXiv:2609.26261, 
which beat GEPA on 3 of 4 agentic benchmarks by +5.7 percentage points on average under 
matched data access at over 22× lower cost) 
124 

—at $0.4375 off-peak ($0.8751 peak) 
10 
. 
 
5. Zero-Clutter v1.0 Engineering and Launch Blueprint 
Save this document directly into docs/V1_ARCHITECTURE_AND_ROADMAP.md and hand it 
to your VS Code coding agent (Kilo Code or Google Antigravity) to execute Phase 1. Keep your 
existing 308 passing tests green throughout while refactoring into a clean, installable Python 
3.11+ package (pyproject.toml via uv / pip). 


Target v1.0 Module Architecture 
Module Path Primary Responsibility Key Dependencies & Hard Invariants 
dual_key/crypto/vault.py 
Master seal encryption, 
unsealing, and legacy 
migration 
argon2-cffi (m=64 MiB, 
t=3, p=4, 16B salt); 
read-only scrypt (N=2^17, 
r=8, p=1) migrator; 
fail-closed, zero plaintext 
fallback 
40 
dual_key/crypto/keytree.py 
One-way HKDF-SHA256 
hierarchy and 
per-compartment AEAD 
sealing 
cryptography (HKDF, 
AESGCM); 5 canonical 
compartments; 12B nonce + 
16B tag; canonical sorted 
JSON AAD (v, sid, turn, 
comp, sym_sha256) 
10 
dual_key/crypto/biscuit_po
licy.py 
Mode-2 attenuated 
capability sub-seal minting 
and verification 
biscuit-python>=0.4.0; 
Ed25519 append-only 
blocks; verifier supplies 
ambient time/turn facts and 
rejects widening blocks 
7 

dual_key/crypto/recovery.p
y 
Zero-backdoor offline 2-of-3 
master key backup and 
restore 
shamir-mnemonic>=0.3.0 
(SLIP-0039); CLI-only 
(never MCP); zero 
bytearray buffers after use; 
refuse non-TTY stdout 
62 
dual_key/state/ledger.py 
Persistent replay, turn-cap, 
clock-rollback, and 
revocation ledger 
sqlite3 (WAL, 
synchronous=FULL, 
busy_timeout=5000); 
single BEGIN IMMEDIATE 
transaction per check 
9 
dual_key/mcp_server/serv
er.py 
Thin local MCP Front Door 
exposing 5 minimal tools 
Official mcp>=2.3.0 
(MCPServer); stdio 
transport; zero stdout 
writes; scrubbed stderr 
logging 
8 
dual_key/mcp_server/keyri
ng_bridge.py 
Cross-platform OS keyring 
handle storage for 
out-of-band unlock 
keyring; stores strictly a 
64-char hex handle (128B 
UTF-16LE, well under 
Windows's 2,560B cap) 
85 

dual_key/mcp_server/insta
ller.py 
Client config generators for 
Kilo Code, Claude, and 
Antigravity 
Emits absolute executable 
paths; sets Kilo timeout: 
30000 and "mcp" key; 
defaults Antigravity to global 
~/.gemini/config/mcp_confi
g.json 
95 
dual_key/codex/lexicon_a
udit.py 
Zero-cost cross-tokenizer 
Plane-0 atomicity verifier 
Local DeepSeek 
tokenizer.json + free 
Anthropic 
messages.count_tokens + 
free Gemini 
models.countTokens (10× 
delta probe) 
13 
dual_key/codex/anti_leak.
py 
Deterministic output 
validator and 
prompt-injection data 
delimiters 
Runs outside LLM; wraps 
decrypted historical 
compartment views in 
non-instruction data 
boundaries 
75 
dual_key/cli.py 
Out-of-band operator CLI 
(init, unlock, lock, 
mint-subseal, revoke, 
recovery-split, mcp-install) 
Reads passphrases strictly 
via getpass or 
--password-file; no 

SQL 
--password CLI flag; never 
logs secrets 
dual_key/bench/eval_v1.p
y 
7-suite off-peak 
DeepSeek-V4.1-Flash-1214 
benchmark and CASD 
exporter 
Targets off-peak cached 
execution (~$0.44 
modeled); includes 1214 
short-prompt regression 
guard 
10 
Core SQLite Ledger Contract (dual_key/state/ledger.py) 
Implement this exact fail-closed schema before connecting any MCP tools: 
 
PRAGMA journal_mode = WAL; 
PRAGMA synchronous = FULL; 
PRAGMA foreign_keys = ON; 
PRAGMA busy_timeout = 5000; 
 
CREATE TABLE IF NOT EXISTS clock_state ( 
    id INTEGER PRIMARY KEY CHECK (id = 1), 
    high_water_utc INTEGER NOT NULL 
); 
 
CREATE TABLE IF NOT EXISTS seals ( 
    seal_id TEXT PRIMARY KEY, 
    session_id TEXT NOT NULL, 
    mode TEXT NOT NULL CHECK (mode IN ('master', 'biscuit', 'offline_bundle')), 
    allowed_compartments TEXT NOT NULL, 
    max_turns INTEGER NOT NULL, 
    turns_used INTEGER NOT NULL DEFAULT 0, 
    last_turn_index INTEGER NOT NULL DEFAULT -1, 
    exp_utc INTEGER NOT NULL, 
    created_utc INTEGER NOT NULL 
); 
 
CREATE TABLE IF NOT EXISTS consumed_nonces ( 
    jti TEXT PRIMARY KEY, 
    seal_id TEXT NOT NULL REFERENCES seals(seal_id), 
    consumed_utc INTEGER NOT NULL 

); 
 
CREATE TABLE IF NOT EXISTS revoked_seals ( 
    seal_id TEXT PRIMARY KEY, 
    revoked_utc INTEGER NOT NULL, 
    reason TEXT NOT NULL DEFAULT '' 
); 
Phased Engineering and Launch Roadmap 
Phase 1 — Aegis Seal v2 Cryptography and SQLite Hardening (Week 1) 
1. Build vault.py and keytree.py: Implement Argon2id (m=64 MiB, t=3, p=4) master seal 
wrapping with a legacy read-only scrypt migrator, plus the HKDF-SHA256 K_master -> 
K_session -> K_epoch -> K_comp tree sealing all five compartments with 
AES-256-GCM and canonical JSON AAD (v, sid, turn, comp, sym_sha256) 
2. 10 
3. . 
4. Build biscuit_policy.py: Wrap biscuit-python 0.4.0 to mint, attenuate, and verify Mode-2 
capability sub-seals (session_id, allowed_compartments, exp_utc, max_turns, jti) 
5. 7 
6. . Write negative tests verifying scope widening, expiry extension, and 
cross-compartment decryption all fail closed. 
7. Build ledger.py and recovery.py: Implement the SQLite WAL BEGIN IMMEDIATE 
replay, revocation, and clock-rollback ledger 
8. 9 
9. , plus standalone offline SLIP-0039 (shamir-mnemonic>=0.3.0) 2-of-3 recovery 
commands 
10. 62 
11. . 
12. Phase 1 Acceptance Gate: All 308 existing tests remain green, plus at least 40 new 
adversarial tests passing (covering multi-process SQLite race contention, 61-second 
clock-rollback rejection, AAD turn-swap tampering, and SLIP-0039 round-trip recovery). 
Phase 2 — Local Python MCP Front Door and Out-of-Band Keyring Unlock (Week 2) 
1. Build keyring_bridge.py and cli.py: Implement dualkey unlock --ttl 30m and dualkey 
lock, asserting len(secret_hex.encode("utf-16-le")) <= 512 to stay safely below 
Windows Credential Manager's 2,560-byte CRED_MAX_CREDENTIAL_BLOB_SIZE 
cap 
2. 90 

3. . 
4. Build mcp_server/server.py: Implement the 5 minimal tools using official mcp v2.3.0+ 
MCPServer over stdio 
5. 8 
6. . Add an automated subprocess test asserting zero non-JSON-RPC bytes on stdout and 
zero passphrase or key substrings across stderr, tool outputs, and logs 
7. 80 
8. . 
9. Build installer.py and Verify Live Clients: Generate valid configs for Kilo Code 
(kilo.jsonc under "mcp" with "type": "local", timeout: 30000), Claude Code (.mcp.json / 
~/.claude.json), and Google Antigravity (~/.gemini/config/mcp_config.json) 
10. 95 
11. . Verify tool discovery in npx @modelcontextprotocol/inspector --cli and inside live Kilo 
Code and Antigravity sessions 
12. 75 
13. . 
14. Phase 2 Acceptance Gate: Complete a real multi-turn coding session in Kilo Code 
sealing compartments, minting a 1-hour summary_public + redacted_diff sub-seal, 
confirming raw_pii_vault cryptographically rejects decryption, and revoking the sub-seal 
live. 
Phase 3 — Zero-Dollar Tokenizer Audit, $0.44 Benchmark, and CASD Pass (Week 3) 
1. Run lexicon_audit.py ($0.00): Execute 1-token atomicity audits across local 
DeepSeek-V4.1-Flash-1214 tokenizer.json, Anthropic messages.count_tokens 
(claude-opus-5-6), and Gemini models.countTokens 
2. 13 
3. . Prune every glyph exceeding 1 token and freeze obsidian_codex_v1.md. 
4. Run eval_v1.py Off-Peak (~$0.44 Modeled): Execute Suites 2–7 on 
DeepSeek-V4.1-Flash-1214 outside 03:00–06:00 and 08:00–12:00 SAST weekdays, 
verifying the 1214 short-prompt regression guard, 30-task Raw-vs-Codex accuracy 
parity, 200-turn drift stability, and two offline CASD telemetry distillation passes validated 
on a 30-task held-out split 
5. 10 
6. . 
7. Phase 3 Acceptance Gate: Export reproducible JSON benchmark reports proving 
100% 1-token lexicon atomicity across all three tokenizers, ≥95% task accuracy parity 
against raw English with measurable token compression, 0% unauthorized compartment 
decrypts, and 0% secret leakage into MCP or LLM logs. 

Phase 4 — Zero-Clutter Packaging and Public v1.0 Launch (Week 4) 
1. Package and Document Honestly: Publish dual-key-protocol (pip install 
dual-key-protocol / uvx dual-key-protocol) under MIT or Apache-2.0 with a 60-second 
quickstart, an explicit Threat Model & Honest Guarantees table (separating 
crypto-enforced compartment isolation from advisory offline expiry and symbolic 
compression), and the reproducible benchmark harness. 
2. Launch Positioning: Release as "PGP & Programmable View Keys for AI Sessions 
(MCP-Native)", anchored by a 90-second VS Code + terminal walkthrough showing an 
engineer sealing a sensitive client session in Kilo Code, minting a 1-hour redacted client 
view key, and demonstrating cryptographic rejection on raw_pii_vault. 
3. v2.0 Expansion Trigger (Only After Real v1.0 Pull): Once developers adopt v1.0 view 
keys in production, build the v2.0 Split-Horizon Audit Pack (hash-chained append-only 
audit logs, separated active-agent signing key vs. offline forensic auditor decryption key, 
and POPIA Section 71(3) / EU AI Act Article 12 export schemas ahead of December 
2027) 
4. 2 
5. . 
Explicit Non-Goals (Zero-Bloat Guardrails for v1.0) 
Instruct your coding agent to reject scope expansion into any of the following during v1.0: 
● No blockchain, tokenomics, or on-chain anchoring (avoiding ChainMemory's gas 
fees and permanent on-chain bloat) 
● 48 
● . 
● No custom A2A transport, OAuth authorization server, or multi-tenant cloud 
backend (stay strictly local-first stdio MCP). 
● No weak-vs-frontier capability gate puzzles (counterproductive against BabelTele 
transferability and late-2026 anti-neuralese classifiers) 
● 6 
● . 
● No bespoke cryptography (rely exclusively on cryptography HKDF/AES-256-GCM, 
argon2-cffi, biscuit-python, and shamir-mnemonic). 
● No confidential GPU enclave, OD-Stega logit sampler, or LatentMAS integration 
(strictly out of scope for model-agnostic v1.0). 
Works cited 
1. Timeline for the Implementation of the EU AI Act | AI Act Service Desk, 
https://ai-act-service-desk.ec.europa.eu/en/ai-act/timeline/timeline-implementatio
n-eu-ai-act 

2. EU AI Act Compliance Checklist: What to Do and By When | Moring AI, 
https://www.moring.ai/learn/eu-ai-act-compliance-checklist/ 
3. POPIA AI Compliance The Critical 2026 Gap Nobody Audits, 
https://www.ultimedia.co.za/popia-ai-compliance-south-africa-2026/ 
4. AI Governance & Regulation in South Africa - MJ Kotze Inc, 
https://mjkinc.co.za/software-technology-law/ai-governance 
5. Large Language Models Do Not Always Need Readable ... - arXiv, 
https://arxiv.org/html/2606.19857v1 
6. Large Language Models Do Not Always Need Readable Language, 
https://www.alphaxiv.org/abs/2606.19857 
7. biscuit-python - PyPI, https://pypi.org/project/biscuit-python/ 
8. The official Python SDK for Model Context Protocol servers and clients, 
https://github.com/modelcontextprotocol/python-sdk 
9. ZeroGate:Trust-Preserving Fast Paths for Governed AI Agent Runtimes, 
https://arxiv.org/html/2609.25443v1 
10. unknown_url 
11. https://www.eigent.ai/blog/what-is-deepseek-v4-1-flash-1214 
12. Count Claude API tokens before you send a request in Python, 
https://www.kbytechnologies.com/ai/count-claude-api-tokens-before-you-send-a-r
equest-in-python 
13. Clarification on Gemini API countTokens pricing, rate limits, and, 
https://discuss.ai.google.dev/t/gemini-api-counttokens/188451 
14. draft-prakash-aip-02 - Agent Identity Protocol (AIP) - IETF Datatracker, 
https://datatracker.ietf.org/doc/draft-prakash-aip/02/ 
15. Agent Identity Protocol for Verifiable Delegation Across MCP and A2A, 
https://arxiv.org/pdf/2603.24775 
16. Agent Identity Protocol for Verifiable Delegation Across MCP and A2A, 
https://arxiv.org/html/2603.24775v1 
17. Eclipse Biscuit - OpenHaven, https://openhaven.net/protocols/eclipse-biscuit/ 
18. Biscuit vs Macaroons: Comparison (2026) - FAUN.dev, 
https://faun.dev/toolbox/biscuit-vs-macaroons/ 
19. ADCS: An Open Spec for Agent-to-Agent Delegation Chains, 
https://agenticcontrolplane.com/blog/introducing-adcs-delegation-chain-spec 
20. FreshPorts -- security/py-pymacaroons: Macaroon library for Python, 
https://www.freshports.org/security/py-pymacaroons 
21. OAuth for MCP Servers & the Provider Landscape - GitHub Pages, 
https://brendanjameslynskey.github.io/OAuth_for_MCP/ 
22. RFC 9901: Selective Disclosure for JSON Web Tokens, 
https://www.rfc-editor.org/info/rfc9901/ 

23. Selective-Disclosure-JWTs-SD-JWT-RFC-9901.md - GitHub, 
https://github.com/shreejitverma/The-Distinguished-Engineer/blob/main/20-API-E
ngineering/14-API-Authentication-and-Identity/Selective-Disclosure-JWTs-SD-JW
T-RFC-9901.md 
24. Selective Disclosure for Agent Discovery and Identity Management, 
https://www.ietf.org/archive/id/draft-nandakumar-agent-sd-jwt-02.html 
25. SD-JWT & SD-JWT VC: selective disclosure for EUDI wallets, 
https://ecdsa.com/learn/sd-jwt-vc-and-eudi-wallet 
26. What is SD-JWT? Selective Disclosure JSON Web Token Explained, 
https://passtru.io/fr-fr/resources/glossary/sd-jwt 
27. SD-JWT Selective Disclosure: A Deep Dive | ElevenID LLC, 
https://www.elevenidllc.com/blog/sd-jwt-selective-disclosure-deep-dive 
28. Compositional Security for Agentic Coding Harnesses - arXiv, 
https://arxiv.org/abs/2611.13960 
29. https://arxiv.org/pdf/2611.13960 
30. https://arxiv.org/html/2611.13960v1 
31. Neuralese: When AI Agents Stop Thinking in Words - Corti.com, 
https://corti.com/neuralese-when-ai-agents-stop-thinking-in-words/ 
32. Reading Neuralese: A World Where AIs No Longer Need Human, 
https://note.com/kagawatomo/n/n4d690f393b16?hl=en 
33. Introducing Claude Opus 5.6 and Claude Sonnet 5.6 - Anthropic, 
https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 
34. What's new in Claude Opus 5.5, 
https://platform.claude.com/docs/en/models/opus-5-5/whats-new-opus-5-5 
35. Anthropic launches Claude Opus 5.6 and Sonnet 5.6, 
https://www.testingcatalog.com/anthropic-launches-claude-opus-5-6-and-sonnet-
5-6/ 
36. Claude Opus 5.6 vs Claude Mythos 5.2: Same Model, Harder Gate, 
https://www.orcarouter.ai/blog/claude-opus-5-6-vs-claude-mythos-5-2 
37. Screenpipe Alternatives (2026): 7 Compared - LUCI, 
https://luci.memories.ai/alternatives/screenpipe 
38. Rewind AI Alternatives for Private Memory (2026) - MemX, 
https://memx.app/alternatives/rewind-ai/ 
39. Active Internet-Drafts - IETF Datatracker, https://datatracker.ietf.org/doc/active/ 
40. https://www.ietf.org/ietf-ftp/internet-drafts/draft-ferro-apertomemory-02.txt 
41. #57.1 - User-Owned Memory and Knowledge Bases: Market Scan, 
https://intelcraft.ai/notes/57-1-user-owned-memory-and-knowledge-bases-market
-scan-116e133d 

42. Full specification · OCP 0.4 · Open Continuity Protocol, 
https://opencontinuity.org/specification/0.4/full/ 
43. Best Rewind AI Alternatives (2026): Private AI Memory for Mac, 
https://evermind.ai/blogs/rewind-alternatives-for-personal-ai-memory 
44. Screenpipe Review: Privacy, Pricing, Local Recording, MCP, 
https://www.promptquorum.com/power-local-llm/screenpipe-review 
45. Building Persistent Memory for a Therapy AI Assistant - Mem0, 
https://mem0.ai/library/agent-memory/building-persistent-memory-for-a-therapy-a
i-assistant 
46. The Ultimate Guide to OpenClaw Mem0: Fixing AI Agent Amnesia, 
https://skywork.ai/skypage/en/openclaw-ai-agent-amnesia/203857984709381734
4 
47. MemOS - Learn AI - Miraheze, https://ai.miraheze.org/wiki/MemOS 
48. Api — ChainMemory Docs, https://docs.chainmemory.ai/api 
49. ChainMemory Docs — Complete Documentation, https://docs.chainmemory.ai/ 
50. For founders · Seed2Table Labs, https://seed2table.us/founders 
51. Miami AI News | Artificial Intelligence News, Research & Startups, 
https://ainews.miami/ 
52. The 5 Best macOS Secrets Managers for Developers in 2026, 
https://noboxdev.com/blog/best-macos-secrets-manager-2026 
53. All About the A2A Protocol, Now Part of the Agentic AI Foundation, 
https://rohitghumare.com/blog/a2a-protocol/ 
54. AI Memory Portability: Why Your AI Still Does Not Know You When, 
https://www.maximem.ai/blog/ai-memory-portability 
55. Google Antigravity MCP & Skills Setup Guide: mcp_config.json, agy, 
https://mcp.so/blog/google-antigravity-mcp-skills-setup 
56. Kilo Code | clients.dev, https://clients.dev/clients/kilo 
57. South Africa's software and AI security rules: a 90-day plan for 2026, 
https://safeguard.sh/resources/blog/south-africa-software-supply-chain-and-ai-se
curity-rules-regulators-deadlines-and-a-90-day-plan 
58. THE ALGORITHMIC SEANCE AJS South Africa, 
https://ajs.co.za/2026/10/14/the-algorithmic-seance/ 
59. EU AI Act Digital Omnibus 2026: What It Changes, 
https://www.regulation-ai.eu/en/omnibus/ 
60. EU AI Governance 2026: AI Act Enforcement & Guidance, 
https://gaeedu.org/ai-governance-profiles/european-union 
61. certacrypt/docs/resources.md at master - GitHub, 
https://github.com/fsteff/certacrypt/blob/master/docs/resources.md 

62. Implementation of SLIP-0039 Shamir mnemonic secret sharing, 
https://www.freshports.org/security/py-shamir-mnemonic 
63. sseed - PyPI, https://pypi.org/project/sseed/ 
64. python-shamir-mnemonic - Trezor - GitHub, 
https://github.com/trezor/python-shamir-mnemonic/ 
65. Argon2id, scrypt, bcrypt, PBKDF2: reading the OWASP parameter, 
https://dev.to/ricco020/argon2id-scrypt-bcrypt-pbkdf2-reading-the-owasp-paramet
er-table-and-picking-a-row-2i5n 
66. scrypt vs Argon2 (Argon2id) for Password Hashing - MojoAuth, 
https://mojoauth.com/security-guides/scrypt-vs-argon2 
67. Password storage: Argon2id, bcrypt, and scrypt compared - Exploitr, 
https://exploitr.com/articles/password-storage-argon2id-bcrypt-scrypt/ 
68. Argon2id vs bcrypt vs scrypt: OWASP Parameters, Benchmarked, 
https://patotski.com/blog/argon2-vs-bcrypt-vs-scrypt/ 
69. Argon2 vs Bcrypt vs Scrypt vs PBKDF2 (2026) - Deepak Gupta, 
https://guptadeepak.com/password-hashing-argon2-vs-bcrypt-vs-scrypt-vs-pbkdf
2/ 
70. TriSovereign-ZT: lineage-aware zero-trust authorization for human, 
https://www.frontiersin.org/journals/artificial-intelligence/articles/10.3389/frai.2026
.2047530/full 
71. AI Agent Safety: Deleting the Supervisor Does Not Stop the Queue, 
https://www.tdcommons.org/cgi/viewcontent.cgi?article=14148&context=dpubs_s
eries 
72. GitHub - Dicklesworthstone/frankensqlite, 
https://github.com/dicklesworthstone/frankensqlite 
73. draft-das-ai-agent-mcp-threat-defense-00 - IETF Datatracker, 
https://datatracker.ietf.org/doc/draft-das-ai-agent-mcp-threat-defense/ 
74. Architecture — documentation · Roboarbiter, 
https://roboarbiter.com/docs/architecture 
75. Python MCP Server: Build One With FastMCP or the Official SDK, 
https://fastero.com/blog/python-mcp-server 
76. Model Context Protocol Release Notes - Releasebot, 
https://releasebot.io/updates/modelcontextprotocol 
77. FastMCP Updates, https://gofastmcp.com/docs/updates 
78. Practical Guide to MCP (Model Context Protocol) in Python, 
https://dev.to/m_sea_bass/practical-guide-to-mcp-model-context-protocol-in-pyth
on-ijd 

79. Claude Code MCP Server: Complete Setup Guide (2026), 
https://www.ksred.com/claude-code-as-an-mcp-server-an-interesting-capability-w
orth-understanding/ 
80. KiroCrew/docs/system-specs/modules/cli.md at main - GitHub, 
https://github.com/kirodotdev/KiroCrew/blob/main/docs/system-specs/modules/cli
.md 
81. Build an MCP server - Model Context Protocol, 
https://modelcontextprotocol.io/docs/2026-07-28/develop/build-server 
82. llms - full.txt - What is the Model Context Protocol (MCP)?, 
https://modelcontextprotocol.io/llms-full.txt 
83. Python MCP Server: An In-Depth Guide for AI Engineers - Skywork, 
https://skywork.ai/skypage/en/Python-MCP-Server-An-In-Depth-Guide-for-AI-Eng
ineers/1972577134529540096 
84. 2026-05-10-001-feat-pivot-to-agentic-retrieval-mcp-server-plan.md, 
https://github.com/njfio/rs-agent-code-utility/blob/main/docs/plans/2026-05-10-00
1-feat-pivot-to-agentic-retrieval-mcp-server-plan.md 
85. Passwords, Secrets and Environments: A Practical Map - Number ONE, 
https://number1.co.za/passwords-secrets-and-environments/ 
86. Credential storage - SHAZAM Econometrics & Data Analysis, 
https://econometrics.com/documentation/topic-guides/credential-storage 
87. Forced re-login every ~55 minutes on Windows due to keyring JSON, 
https://discuss.ai.google.dev/t/forced-re-login-every-55-minutes-on-windows-due-
to-keyring-json-parse-error-composite-token-storage-go/203614 
88. Support longer passwords in Windows #540 - jaraco/keyring - GitHub, 
https://github.com/jaraco/keyring/issues/540 
89. Canva MCP OAuth login fails on Windows (keychain set, 
https://discuss.ai.google.dev/t/canva-mcp-oauth-login-fails-on-windows-keychain-
set-not-enough-memory-resources/211559 
90. [Windows] Monitoring id_token never persists in keyring (>1280 chars), 
https://github.com/aws-solutions-library-samples/guidance-for-claude-code-with-a
mazon-bedrock/issues/427 
91. SNOW-3794266: OAuth token caching on Windows crashes with, 
https://github.com/snowflakedb/snowflake-connector-python/issues/2930 
92. Copilot CLI floods Windows Credential Manager with ... - GitHub, 
https://github.com/github/copilot-cli/issues/5591 
93. secrets: overview - Innovative Systems, 
https://www.innovativesystems.ca/projects/malvolio/vault/developer/01-overview.
html 

94. google-gemini/gemini-cli security scan | Agentic Trust Registry, 
https://agentictrustregistry.com/c/google-gemini/gemini-cli/ 
95. Using MCP in Kilo Code, https://kilo.ai/docs/automate/mcp/using-in-kilo-code 
96. Kilo Code MCP Remote Machines — AI Commander Harness, 
https://aicommander.dev/with-kilocode/ 
97. Grok Build (formerly Cursor) to Kilo Code Migration Guide, 
https://kilo.ai/articles/cursor-to-kilo-migration-guide 
98. Connect to MCP servers - Claude Code Docs, 
https://code.claude.com/docs/en/mcp-quickstart 
99. Connect Claude Code to tools via MCP, https://code.claude.com/docs/en/mcp 
100. Claude Desktop MCP Setup (2026): JSON, OAuth & .mcpb Guide, 
https://aiagentskit.com/blog/claude-desktop-mcp-setup/ 
101. How Do I Connect an MCP Server to Claude Desktop or Claude, 
https://dialforit.com/de/blog/connect-mcp-server-claude 
102. Docs say claude_desktop_config.json MCP servers "will not appear, 
https://github.com/anthropics/claude-code/issues/64464 
103. MCP | Google Antigravity Docs, https://antigravity.google/docs/mcp/ 
104. Project-local `.antigravitycli/mcp_config.json` `mcpServers` is read, 
https://github.com/google-antigravity/antigravity-cli/issues/60 
105. How to Connect MCP Servers to Google Antigravity with Arcade.dev, 
https://www.arcade.dev/blog/how-to-connect-mcp-antigravity/ 
106. Tokenizer Quirks: Claude, GPT, and Gemini Don't Count the Same, 
https://dev.to/gabrielanhaia/tokenizer-quirks-claude-gpt-and-gemini-dont-count-th
e-same-text-the-same-way-1522 
107. Token Counter and AI Cost Calculator for Claude, GPT and Gemini, 
https://replicas.dev/tools/token-counter 
108. How to Count Claude Tokens: Counting API, Rules of Thumb, Cost, 
https://aicostlabs.com/blog/how-to-count-claude-tokens 
109. BPE Tokenizer: Training and Tokenization Explained, 
https://blog.langformers.com/bpe-tokenizer-explained/ 
110. Release DeepSeek-V4.1-Flash-1214 - Hugging Face, 
https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/commit/8108c1f
477ea07125394e8be834696f6f9b13cfe 
111. deepseek-recipe/docs/tokenizer.md at main - GitHub, 
https://github.com/deepseek-ai/deepseek-recipe/blob/main/docs/tokenizer.md 
112. Python SDK - Claude Platform Docs, 
https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/python 
113. Claude API in Python cheat sheet - Jahanzaib.ai, 
https://www.jahanzaib.ai/cheat-sheet/claude-api-in-python-cheat-sheet 

114. Direct Gemini Developer API countTokens: Free Tier billing and, 
https://discuss.ai.google.dev/t/direct-gemini-developer-api-counttokens-free-tier-b
illing-and-quota-clarification/190706 
115. Billing - Gemini API | Google AI Studio, 
https://aistudio.google.com/docs/billing 
116. Dissecting Gemini's Tokenizer and Token Scores - Dejan SEO, 
https://dejan.ai/blog/gemini-toknizer/ 
117. The Hidden Engine of AI: Cracking the GPT Tokenizer | by Naren Suri, 
https://medium.com/@SuriNaren/the-hidden-engine-of-ai-cracking-the-gpt-tokeni
zer-9c40129ffcf0 
118. Mathematical Foundations of Cross-Lingual Vulnerabilities in LLMs, 
https://www.mdpi.com/2227-7390/14/11/1849 
119. NEST: Nascent Encoded Steganographic Thoughts - arXiv, 
https://arxiv.org/pdf/2602.14095 
120. NEST: Nascent Encoded Steganographic Thoughts - OpenReview, 
https://openreview.net/pdf?id=YDEDQMrKt1 
121. deepseek-ai/DeepSeek-V4.1-Flash-1214 - Hugging Face, 
https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/discussions/27 
122. Models & Pricing - DeepSeek API Docs, 
https://api-docs.deepseek.com/quick_start/pricing/ 
123. DeepSeek Pricing: A 50x Cache Lever and a 2x Clock - OrcaRouter, 
https://www.orcarouter.ai/blog/deepseek-peak-pricing 
124. https://arxiv.org/abs/2609.26261 