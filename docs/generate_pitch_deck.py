"""Historical generator for the previous 7-slide 16:9 VoiceKhata draft PDF.

Preserved for reproducibility only: this script does NOT generate the final
8-slide submission pitch deck (`docs/VoiceKhata_Pitch_Deck.pdf`).
"""

from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
from reportlab.pdfgen import canvas

W, H = 960, 540  # 16:9 widescreen points

# Palette
BG_WARM = colors.HexColor("#F8F7F4")
EMERALD_DARK = colors.HexColor("#064E3B")
EMERALD = colors.HexColor("#047857")
EMERALD_LIGHT = colors.HexColor("#ECFDF5")
AMBER = colors.HexColor("#D97706")
AMBER_LIGHT = colors.HexColor("#FFFBEB")
ROSE = colors.HexColor("#BE123C")
ROSE_LIGHT = colors.HexColor("#FFF1F2")
SKY = colors.HexColor("#0369A1")
SKY_LIGHT = colors.HexColor("#F0F9FF")
INK = colors.HexColor("#1C1917")
MUTED = colors.HexColor("#57534E")
BORDER = colors.HexColor("#E7E5E4")
WHITE = colors.white


def draw_para(
    c: canvas.Canvas,
    text: str,
    x: float,
    top_y: float,
    width: float,
    font_size: int = 12,
    leading: int = 17,
    color=INK,
    bold: bool = False,
) -> float:
    """Draw a wrapped paragraph from top_y downward; return bottom y."""
    style = ParagraphStyle(
        "p",
        fontName="Helvetica-Bold" if bold else "Helvetica",
        fontSize=font_size,
        leading=leading,
        textColor=color,
    )
    p = Paragraph(text.replace("\n", "<br/>"), style)
    _, ph = p.wrap(width, 400)
    p.drawOn(c, x, top_y - ph)
    return top_y - ph


def draw_card(
    c: canvas.Canvas,
    x: float,
    y: float,
    w: float,
    h: float,
    fill=WHITE,
    stroke=BORDER,
    radius: int = 12,
    top_accent=None,
) -> None:
    """Draw a rounded card with optional top accent stripe."""
    c.saveState()
    c.setFillColor(fill)
    c.setStrokeColor(stroke)
    c.setLineWidth(1)
    c.roundRect(x, y, w, h, radius, stroke=1, fill=1)
    if top_accent is not None:
        c.setFillColor(top_accent)
        c.roundRect(x, y + h - 6, w, 6, 3, stroke=0, fill=1)
    c.restoreState()


def draw_slide_chrome(
    c: canvas.Canvas, slide_num: int, total: int, tag: str, title: str, subtitle: str
) -> None:
    """Draw consistent top header bar, title, and footer across content slides."""
    c.setFillColor(BG_WARM)
    c.rect(0, 0, W, H, stroke=0, fill=1)

    # Top accent bar
    c.setFillColor(EMERALD_DARK)
    c.rect(0, H - 10, W, 10, stroke=0, fill=1)

    # Section tag pill sized dynamically to prevent clipping
    tag_upper = tag.upper()
    pill_w = max(145, c.stringWidth(tag_upper, "Helvetica-Bold", 9) + 26)
    c.setFillColor(EMERALD_LIGHT)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(0.75)
    c.roundRect(44, H - 52, pill_w, 22, 11, stroke=1, fill=1)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(56, H - 44, tag_upper)

    # Title & subtitle
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 24)
    c.drawString(44, H - 84, title)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 12)
    c.drawString(44, H - 104, subtitle)

    # Divider line
    c.setStrokeColor(BORDER)
    c.setLineWidth(1)
    c.line(44, H - 116, W - 44, H - 116)

    # Footer
    c.setStrokeColor(BORDER)
    c.line(44, 34, W - 44, 34)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 9)
    c.drawString(44, 18, "VoiceKhata  |  Speak. Record. Remind. Collect.  |  Livelihoods & Small Business")
    c.setFont("Helvetica-Bold", 9)
    c.drawRightString(W - 44, 18, f"Slide {slide_num} / {total}")


def slide_1_cover(c: canvas.Canvas) -> None:
    """Slide 1: Title / Cover."""
    c.setFillColor(EMERALD_DARK)
    c.rect(0, 0, W, H, stroke=0, fill=1)

    # Subtle decorative accent strip
    c.setFillColor(AMBER)
    c.rect(0, 0, 14, H, stroke=0, fill=1)

    # Hackathon Theme Pill
    c.setFillColor(colors.HexColor("#065F46"))
    c.setStrokeColor(AMBER)
    c.setLineWidth(1)
    c.roundRect(64, H - 82, 275, 28, 14, stroke=1, fill=1)
    c.setFillColor(colors.HexColor("#FDE68A"))
    c.setFont("Helvetica-Bold", 10)
    c.drawString(80, H - 72, "THEME: LIVELIHOODS & SMALL BUSINESS")

    # Brand Title & Tagline
    c.setFillColor(WHITE)
    c.setFont("Helvetica-Bold", 50)
    c.drawString(64, H - 160, "VoiceKhata")
    c.setFillColor(colors.HexColor("#FCD34D"))
    c.setFont("Helvetica-Bold", 22)
    c.drawString(64, H - 196, "Speak. Record. Remind. Collect.")

    draw_para(
        c,
        "A voice-first digital credit ledger (khata) for Indian kirana shops and small merchants. "
        "Record customer credit and payments in English, Hinglish, or Tenglish with zero typing friction.",
        x=64,
        top_y=H - 220,
        width=540,
        font_size=14,
        leading=21,
        color=colors.HexColor("#D1FAE5"),
    )

    # Sample Voice Card on Right
    draw_card(c, 636, 175, 276, 260, fill=colors.HexColor("#065F46"), stroke=colors.HexColor("#10B981"), radius=16, top_accent=AMBER)
    c.setFillColor(colors.HexColor("#FDE68A"))
    c.setFont("Helvetica-Bold", 10)
    c.drawString(656, 404, "VOICE COMMAND EXAMPLE")
    draw_para(
        c,
        '"Ramesh khata lo 100 rupees add cheyyi"',
        x=656,
        top_y=390,
        width=236,
        font_size=15,
        leading=21,
        color=WHITE,
        bold=True,
    )
    draw_para(
        c,
        "1. Detects Tenglish + Rs. 100 credit\n"
        "2. Disambiguates Ramesh Kumar vs Reddy\n"
        "3. Speaks confirmation prompt aloud\n"
        "4. Commits exact integer paise to SQLite",
        x=656,
        top_y=325,
        width=236,
        font_size=11,
        leading=18,
        color=colors.HexColor("#D1FAE5"),
    )

    # Bottom 3 Highlight Pills
    pillars = [
        ("Multilingual Voice", "English, Hinglish & Tenglish (en-IN / hi-IN / te-IN)"),
        ("Safe Financial Math", "Integer paise, idempotent IDs & explicit confirm"),
        ("Zero-Key Deployment", "docker compose up --build on localhost:3000"),
    ]
    for idx, (head, desc) in enumerate(pillars):
        px = 64 + idx * 288
        draw_card(c, px, 56, 268, 86, fill=colors.HexColor("#022C22"), stroke=colors.HexColor("#059669"), radius=12)
        c.setFillColor(colors.HexColor("#FCD34D"))
        c.setFont("Helvetica-Bold", 12)
        c.drawString(px + 16, 114, head)
        draw_para(c, desc, px + 16, 104, 236, font_size=10, leading=14, color=colors.HexColor("#ECFDF5"))

    c.setFillColor(colors.HexColor("#A7F3D0"))
    c.setFont("Helvetica", 9)
    c.drawRightString(W - 44, 20, "Slide 1 / 7")
    c.showPage()


def slide_2_problem(c: canvas.Canvas) -> None:
    """Slide 2: Problem."""
    draw_slide_chrome(
        c, 2, 7,
        "01  The Problem",
        "Paper Khata Books Leak Revenue & Trust",
        "Neighborhood kirana shops run on informal daily credit (udhaar), but manual bookkeeping breaks down at the counter.",
    )

    cards = [
        (
            "Forgotten & Delayed Entries",
            ROSE,
            "During peak rush hours, shopkeepers serve 5-10 buyers at once. Credit entries meant to be written later are forgotten, causing direct daily income loss.",
        ),
        (
            "Manual Calculation Errors",
            AMBER,
            "Flipping across torn notebook pages and totaling dozens of Rs. 20 to Rs. 500 entries by hand produces arithmetic mistakes and customer disputes.",
        ),
        (
            "Typing & Language Friction",
            SKY,
            "Most accounting tools assume English typing and complex menus. Small merchants prefer speaking naturally in Telugu, Hindi, or mixed Hinglish/Tenglish.",
        ),
        (
            "Awkward Collection Follow-Ups",
            EMERALD,
            "Without clean monthly balances or polite ready-to-send reminders, merchants hesitate to follow up, locking working capital in overdue credit.",
        ),
    ]

    for i, (heading, accent, body) in enumerate(cards):
        col = i % 2
        row = i // 2
        cx = 44 + col * 444
        cy = 260 - row * 160
        draw_card(c, cx, cy, 428, 146, fill=WHITE, stroke=BORDER, radius=14, top_accent=accent)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(cx + 20, cy + 114, heading)
        draw_para(c, body, cx + 20, cy + 100, 388, font_size=11, leading=16, color=MUTED)

    # Bottom Callout
    draw_card(c, 44, 46, W - 88, 38, fill=ROSE_LIGHT, stroke=ROSE, radius=10)
    c.setFillColor(ROSE)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(62, 61, "Key Insight: Writing takes 30+ seconds and interrupts service; speaking takes 3 seconds hands-free.")
    c.showPage()


def slide_3_solution(c: canvas.Canvas) -> None:
    """Slide 3: Solution."""
    draw_slide_chrome(
        c, 3, 7,
        "02  The Solution",
        "VoiceKhata: Voice-First Digital Credit Ledger",
        "Speak naturally in your language, verify safely in one glance, and maintain an auditable passbook automatically.",
    )

    steps = [
        ("1. Speak", EMERALD, "Tap mic and speak in English, Hinglish, or Tenglish (e.g. 'Suresh ne 200 jama kiye')."),
        ("2. Parse & Match", SKY, "Deterministic Python parser extracts intent, exact Rs. amount, item note, and matching customers."),
        ("3. Confirm Safely", AMBER, "Disambiguates duplicate names, reads back TTS prompt, and waits for tap or spoken Yes/Haan/Avunu."),
        ("4. Commit & Remind", EMERALD_DARK, "Atomically updates integer-paise SQLite balance with idempotency and prepares monthly reminders."),
    ]
    for i, (title, accent, desc) in enumerate(steps):
        sx = 44 + i * 222
        draw_card(c, sx, 250, 206, 154, fill=WHITE, stroke=BORDER, radius=14, top_accent=accent)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(sx + 16, 372, title)
        draw_para(c, desc, sx + 16, 356, 174, font_size=10, leading=15, color=MUTED)

    # Safety & Product Pillars below
    draw_card(c, 44, 56, 428, 172, fill=EMERALD_LIGHT, stroke=EMERALD, radius=14)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(64, 200, "Built-In Financial Guardrails")
    draw_para(
        c,
        "• Zero floating-point math: all values stored as integer paise via Decimal.\n"
        "• Mandatory confirmation gate before any ledger commit, add, or delete.\n"
        "• Duplicate-name disambiguation (Ramesh Kumar vs Ramesh Reddy).\n"
        "• Idempotent client_tx_id prevents double-saves on retries or double-taps.",
        64, 186, 390, font_size=11, leading=17, color=INK,
    )

    draw_card(c, 488, 56, 428, 172, fill=WHITE, stroke=BORDER, radius=14, top_accent=AMBER)
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(508, 200, "Complete Merchant Workflow")
    draw_para(
        c,
        "• Interactive Dashboard: pending dues, today's pulse, recovery rate, 1-tap Settle.\n"
        "• Full Customer Passbooks: running balances, voice transcripts & manual entry.\n"
        "• Voice Queries: balance checks, shop totals, add/remove customer by voice.\n"
        "• Monthly Reminder Previews: localized EN/HI/TE messages with consent toggle.",
        508, 186, 390, font_size=11, leading=17, color=MUTED,
    )
    c.showPage()


def slide_4_users(c: canvas.Canvas) -> None:
    """Slide 4: Users, Beneficiaries & Verified Market Opportunity."""
    draw_slide_chrome(
        c, 4, 7,
        "03  Users, Beneficiaries & Market Opportunity",
        "Built for India's Unorganised Kirana Economy",
        "Quantified national kirana market need with a focused multilingual pilot in Telangana before wider rollout.",
    )

    draw_card(c, 44, 186, 280, 218, fill=WHITE, stroke=BORDER, radius=14, top_accent=EMERALD)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(62, 376, "Primary Users & Beneficiaries")
    draw_para(
        c,
        "• Solo kirana, grocery, dairy & neighborhood store owners (98% solo-operated).\n"
        "• Households, daily-wage earners & hostel students buying monthly staples on credit.\n"
        "• Benefit: 3-sec hands-free entries, zero math disputes & clear balance previews.",
        62, 358, 244, font_size=10, leading=15, color=MUTED,
    )

    draw_card(c, 340, 186, 280, 218, fill=WHITE, stroke=BORDER, radius=14, top_accent=AMBER)
    c.setFillColor(AMBER)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(358, 376, "India Market Scale (Verified)")
    draw_para(
        c,
        "• ~13 million kirana stores handling 88% of Indian retail; 95% of tx under INR 200 (Invest India).\n"
        "• Retail valued at US$ 1,094B (2025) to US$ 1,407B (2026E); 63% food & grocery, 35M+ jobs (IBEF, Aug 2026).\n"
        "• 2.5 Crore retail/wholesale traders recognized under MSME ambit (PIB, Jul 2021).",
        358, 358, 244, font_size=10, leading=15, color=MUTED,
    )

    draw_card(c, 636, 186, 280, 218, fill=WHITE, stroke=BORDER, radius=14, top_accent=SKY)
    c.setFillColor(SKY)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(654, 376, "Focused Pilot & Rollout Plan")
    draw_para(
        c,
        "• Live Today (Phase 1): te-IN (Telugu/Tenglish), hi-IN (Hindi/Hinglish) & en-IN.\n"
        "• Round 2 Target Pilot: 5-20 neighborhood kirana stores in Telangana for counter validation.\n"
        "• Post-Pilot Scale: Regional Indian languages, offline ASR & UPI/WhatsApp collections.",
        654, 358, 244, font_size=10, leading=15, color=MUTED,
    )

    draw_card(c, 44, 48, W - 88, 120, fill=EMERALD_LIGHT, stroke=EMERALD, radius=14)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(64, 146, "Verified Market & Policy Sources (Distinct National TAM vs Initial Telangana Pilot)")
    draw_para(
        c,
        "1. Invest India — Modernization of Kirana Stores in India: https://www.investindia.gov.in/team-india-blogs/modernization-kirana-stores-india\n"
        "2. IBEF — Indian Retail Industry Report (Aug 2026): https://www.ibef.org/industry/retail-india\n"
        "3. PIB / Ministry of MSME — Retail & Wholesale Traders as MSMEs (02 Jul 2021): https://www.pib.gov.in/PressReleasePage.aspx?PRID=1732193",
        64, 130, W - 128, font_size=9, leading=14, color=INK,
    )
    c.showPage()


def slide_5_architecture(c: canvas.Canvas) -> None:
    """Slide 5: Dependencies & Fallback Strategy."""
    draw_slide_chrome(
        c, 5, 7,
        "04  Dependencies & Fallbacks",
        "Zero-Key Stack with Graceful Offline & Noise Fallbacks",
        "Runs out of the box via Docker Compose on localhost:3000 with zero paid APIs or .env secrets required.",
    )

    # Left Card: Core Stack
    draw_card(c, 44, 62, 428, 344, fill=WHITE, stroke=BORDER, radius=14, top_accent=EMERALD)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(64, 376, "Core Architecture & Dependencies")
    draw_para(
        c,
        "• Frontend: React 18, TypeScript, Vite, Tailwind CSS (mobile-first SPA).\n\n"
        "• Voice Layer: Browser Web Speech API (SpeechRecognition for en-IN, hi-IN, te-IN + window.speechSynthesis TTS).\n\n"
        "• Backend: Python + FastAPI serving both REST /api/* and compiled frontend/dist on port 3000 (single origin, zero CORS pain).\n\n"
        "• Parser: Deterministic rule + phonetic transliteration + fuzzy matcher (voice_parser.py) — zero LLM/API cost.\n\n"
        "• Storage: SQLite (WAL mode, BEGIN IMMEDIATE) persisted in Docker volume voicekhata_data.",
        64, 358, 388, font_size=11, leading=15, color=MUTED,
    )

    # Right Top: Fallback Strategy
    draw_card(c, 488, 224, 428, 182, fill=AMBER_LIGHT, stroke=AMBER, radius=14)
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(508, 378, "Resilient Fallback Strategy")
    draw_para(
        c,
        "• Unsupported / Offline Browser: Built-in text command bar + 1-tap sample chips + full Manual Form Entry.\n"
        "• Misheard Name or Amount: Inline Edit Fields directly inside the Confirming card before committing.\n"
        "• Ambiguous Customers: Candidate picker blocks commit until exact customer is selected.\n"
        "• Reminders: Honest Simulated Delivery preview + copy-to-clipboard (no paid SMS/WhatsApp key needed).",
        508, 362, 388, font_size=10, leading=15, color=INK,
    )

    # Right Bottom: Upgrade Path
    draw_card(c, 488, 62, 428, 146, fill=SKY_LIGHT, stroke=SKY, radius=14)
    c.setFillColor(SKY)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(508, 180, "Modular ASR Upgrade Path")
    draw_para(
        c,
        "Because transcription (SpeechRecognition) is cleanly decoupled from intent parsing (/api/voice/parse), "
        "VoiceKhata can swap in Whisper (on-device/server) or AI4Bharat / Bhashini ASR endpoints later "
        "without rewriting any ledger, database, or confirmation logic.",
        508, 164, 388, font_size=11, leading=16, color=INK,
    )
    c.showPage()


def slide_6_launch(c: canvas.Canvas) -> None:
    """Slide 6: Launch Strategy."""
    draw_slide_chrome(
        c, 6, 7,
        "05  Launch Strategy",
        "Hyper-Local Rollout: Hyderabad & Secunderabad",
        "Validate directly at kirana counters before scaling through merchant trust networks.",
    )

    phases = [
        (
            "Phase 1: Field Discovery",
            "Week 1-2",
            EMERALD,
            "Interview 10 local kirana shopkeepers in Hyderabad & Secunderabad to catalog real Telugu/Tenglish/Hinglish credit phrases, peak-hour habits, and reminder etiquette.",
        ),
        (
            "Phase 2: Neighborhood Pilot",
            "Week 3-6",
            SKY,
            "Deploy with 5-20 neighborhood shops running Telugu/Tenglish voice mode alongside existing paper khata for parallel accuracy validation.",
        ),
        (
            "Phase 3: Accuracy & UX Tuning",
            "Week 7-10",
            AMBER,
            "Expand parser lexicon from real shopkeeper transcripts, tune noisy-counter confirmation prompts, and streamline 1-tap customer settlement.",
        ),
        (
            "Phase 4: Network Growth",
            "Month 3+",
            EMERALD_DARK,
            "Grow organically via shopkeeper associations, wholesale distributor referrals, and customer word-of-mouth from transparent digital passbooks.",
        ),
    ]

    for i, (phase, timing, accent, desc) in enumerate(phases):
        col = i % 2
        row = i // 2
        px = 44 + col * 444
        py = 260 - row * 160
        draw_card(c, px, py, 428, 146, fill=WHITE, stroke=BORDER, radius=14, top_accent=accent)
        c.setFillColor(accent)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(px + 20, py + 118, timing.upper())
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(px + 20, py + 98, phase)
        draw_para(c, desc, px + 20, py + 84, 388, font_size=10.5, leading=15, color=MUTED)

    draw_card(c, 44, 46, W - 88, 38, fill=EMERALD_LIGHT, stroke=EMERALD, radius=10)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(62, 61, "Distribution Advantage: Zero onboarding cost — runs on any Android phone or counter laptop with Chrome.")
    c.showPage()


def slide_7_impact(c: canvas.Canvas) -> None:
    """Slide 7: Impact, Targets, Risks & Roadmap."""
    draw_slide_chrome(
        c, 7, 7,
        "06  Impact, Risks & Roadmap",
        "Measurable Livelihood Impact & Path Forward",
        "Protecting small merchant margins through faster logging, zero math mistakes, and timely monthly collections.",
    )

    # Column 1: Impact & Targets
    draw_card(c, 44, 62, 280, 344, fill=EMERALD_LIGHT, stroke=EMERALD, radius=14)
    c.setFillColor(EMERALD_DARK)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(62, 376, "Impact & Pilot Targets")
    draw_para(
        c,
        "• Faster Logging: Record credit in under 5 seconds vs 30+ seconds in paper books.\n\n"
        "• Zero Math Mistakes: 100% exact paise accounting eliminates balance disputes.\n\n"
        "• Clearer Collections: Polite localized monthly reminders improve on-time recovery.\n\n"
        "• Pilot Success Metrics: 85%+ voice parse acceptance without manual edits & daily active use across pilot shops.",
        62, 356, 244, font_size=11, leading=15, color=INK,
    )

    # Column 2: Risks & Mitigations
    draw_card(c, 340, 62, 280, 344, fill=WHITE, stroke=BORDER, radius=14, top_accent=ROSE)
    c.setFillColor(ROSE)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(358, 376, "Key Risks & Mitigations")
    draw_para(
        c,
        "• Ambient Shop Noise:\n"
        "  Mitigation: Mandatory confirmation gate, strict token checks (no auto-commit on noise), and inline manual edit fallback.\n\n"
        "• Code-Switching & Accents:\n"
        "  Mitigation: Deterministic Hinglish/Tenglish lexicon + Devanagari/Telugu script transliteration + fuzzy customer matching.\n\n"
        "• Duplicate Names:\n"
        "  Mitigation: Candidate disambiguation blocks commit until exact person is picked.",
        358, 356, 244, font_size=10, leading=14, color=MUTED,
    )

    # Column 3: Roadmap
    draw_card(c, 636, 62, 280, 344, fill=WHITE, stroke=BORDER, radius=14, top_accent=AMBER)
    c.setFillColor(AMBER)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(654, 376, "Post-Hackathon Roadmap")
    draw_para(
        c,
        "• Q1 (Pilot Ready):\n"
        "  WhatsApp Business / SMS API integration for consented monthly reminders + UPI payment QR/links.\n\n"
        "• Q2 (Offline & Regional):\n"
        "  On-device Whisper / Bhashini ASR for fully offline noisy counters; add Tamil, Kannada & Marathi.\n\n"
        "• Q3 (Merchant Growth):\n"
        "  Daily cash-vs-credit reconciliation, supplier udhaar tracking, and PDF/CSV passbook exports.",
        654, 356, 244, font_size=10, leading=14, color=MUTED,
    )
    c.showPage()


def main() -> None:
    out_path = Path(__file__).resolve().parent / "VoiceKhata_Pitch_Deck.pdf"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out_path), pagesize=(W, H))
    c.setTitle("VoiceKhata Pitch Deck")
    c.setAuthor("VoiceKhata Team")
    c.setSubject("Livelihoods and Small Business - Voice-First Digital Credit Ledger")

    slide_1_cover(c)
    slide_2_problem(c)
    slide_3_solution(c)
    slide_4_users(c)
    slide_5_architecture(c)
    slide_6_launch(c)
    slide_7_impact(c)

    c.save()
    print(f"Generated {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
