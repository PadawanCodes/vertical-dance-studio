# Schedule page mockup — v1

Reference for the redesigned Schedule (`/schedule`) page.

## Layout summary

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ HEADER (shared from base.html)                                              │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─ HERO (dark olive) ────────────────────────────────────────────────────┐ │
│  │  [★ WEEKLY SCHEDULE]   ★ ·     ·····    arc decoration                 │ │
│  │  CLASS SCHEDULE                                                         │ │
│  │  Find your next session and reserve your spot.                          │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
│  ┌─ FILTER BAR (cream) ───────────────────────────────────────────────────┐ │
│  │  [📅 Week▾]  [▣ Type▾]  [👤 Instructor▾]  [🔍 Search]   [Week|List]    │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
│                                                                             │
│  ┌─ MAIN GRID (~70%) ─────────────────┐  ┌─ RIGHT RAIL (~30%) ───────────┐  │
│  │ TIME │ MON  TUE  WED  THU  FRI  …  │  │  TODAY'S CLASSES              │  │
│  │ 09:00│ [..] [..] [..] [..] [..]     │  │  09:00  Pole Flow  8/12  Book │  │
│  │ 10:30│ [..] [..] [..] [..] [..]     │  │  10:30  Hoop Basics 6/12 Book │  │
│  │ 12:00│ [..]     ..                  │  │  …                            │  │
│  │ ...                                  │  │  View full day schedule →    │  │
│  │                                      │  │                              │  │
│  │ ── color legend bar at bottom ──    │  │  UPCOMING SESSIONS            │  │
│  │ ● Pole tricks  ● Open training      │  │  [Wed MAY 21] Conditioning … │  │
│  │                                      │  │  [Sat MAY 24] Exotic Flow …  │  │
│  └──────────────────────────────────────┘  └──────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Design tokens

- Hero: `--olive-900` bg, cream wordmark, mustard eyebrow pill + star, dot pattern + arcs decoration (matches home hero)
- Filter bar: cream card, olive borders, mustard active toggle
- Grid header (day cells): cream-100, olive labels (Anton font for weekday, smaller date)
- Grid cells (classes): pastel chips colored by `class_type`:
  - **Pole tricks & Flows** → soft olive-tint (`#dfe5cf` bg, olive ink)
  - **Open training** → soft mustard-tint (`#fbecc6` bg, plum-700 ink)
- Today's Classes panel: cream card, time / title / instructor / spots-left / "Book now" mustard button
- Upcoming Sessions: chip per card with olive/plum date pill + title + meta + chevron
- Legend at bottom: same color dots that match the chip colors

## Functionality preserved from existing /schedule

- Week navigation (prev/next week buttons in the Week dropdown)
- Booking (Join / Join Waiting List) using existing `POST /classes/<id>/join`
- "Login required" prompt for anonymous users clicking Book
- Drop class (`POST /classes/drop/<enrollment_id>`)
- Attendance modal (Enrolled / Waiting list)
- "Leave notes for instructors" modal
- Late-drop warning
- Membership "Classes left" counter
- Admin edit-class link

## New behavior

- Click a grid cell or right-rail item → opens a **booking drawer** on the right
  with full class info + all action buttons
- View toggle: **Week View** (grid) ⇄ **List View** (today's layout, restyled)
- Client-side filtering by class type / instructor / search
- "Today's Classes" rail auto-shows current day's classes
- Color-coded class chips by `class_type`
