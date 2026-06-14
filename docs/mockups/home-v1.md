# Home page mockup — v1

Reference mockup for the redesigned home page. Save the PNG/JPG version next to this
file as `home-v1.png` (drag-drop in VS Code, then rename if needed).

## Layout summary

```
┌─────────────────────────────────────────────────────────────────────┐
│  [LOGO]    Home  Schedule  Admin  Community     [👤 Logged in ▼] [⇄ Log out] │
├─────────────────────────────────────────────────────────────────────┤
│  ┌─ HERO (dark olive) ───────────────────────────────────────────┐  │
│  │  [★ WEBSITE REFRESH]                                          │  │
│  │  NEW STUDIO.                              ╭───────────────╮   │  │
│  │  ELEVATED EXPERIENCE.                     │  decorative   │   │  │
│  │  We're moving to a brand new studio …    │  hero artwork │   │  │
│  │  [Explore What's New →]  [📅 View Schedule]  ╰───────────────╯   │  │
│  └───────────────────────────────────────────────────────────────┘  │
│                                                                     │
│  ┌────────────┐ ┌────────────┐ ┌────────────┐                       │
│  │ 🏠 New     │ │ ★ Pardon   │ │ 🔔 Stay    │                       │
│  │  Studio    │ │  Our Dust  │ │  Tuned     │                       │
│  └────────────┘ └────────────┘ └────────────┘                       │
│                                                                     │
│  ┌─ ABOUT (with decor) ────────┐  ┌─ Announcements ───────────┐    │
│  │  [decoration] About Vertical │  │  📢 No announcements yet  │    │
│  │  Arts copy …                 │  └──────────────────────────┘    │
│  │                              │  ┌─ Upcoming Classes ────────┐    │
│  │  Instructors: …              │  │  📅  No upcoming classes  │    │
│  └─────────────────────────────┘  └──────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────┘
```

## Design notes

### Header
- Cream background (`--cream-100` #f7f4d5), olive border bottom
- Logo on left (no background panel, blends with cream)
- Center nav: Home / Schedule / Admin (admin only) / Community (logged-in users)
- Active item: bold olive text with small star + underline arrow
- Right: profile pill with user icon + name + caret; "Log out" link with arrow

### Hero
- Large card, `--olive-900` background, generous border-radius (24-32 px)
- Left column: "WEBSITE REFRESH" pill badge (mustard fill, plum star icon)
- Headline two lines: "NEW STUDIO." (cream) + "ELEVATED EXPERIENCE." (mustard)
- Anton-style condensed display font, ALL CAPS, very large (clamp 3-6 rem)
- Subhead paragraph in cream-50, smaller
- CTA buttons: filled mustard + outlined cream

### Hero decoration (right side)
- Sweeping cream curve, big mustard half-disc with halftone dots, olive concentric arcs,
  big olive starburst centerpiece, scattered cosmic stars (mustard, plum, cream),
  small dot patterns

### Feature cards (3-up)
- Cream cards, soft border, rounded
- Circular olive icon on left (~64 px), icon in mustard
- One has plum-filled circle for variety
- Title in olive uppercase + subtitle in muted ink
- Small plum star top-right as accent

### About card
- Cream card, dark olive panel filling the left ~40% with decoration
  (yellow disc + plum center, stars, concentric lines, dots)
- Right side: title (olive, condensed display font), 2 paragraphs, instructors line

### Announcements + Upcoming Classes
- Stacked on right side, same width as the About card
- Each: icon circle on left, content on right
- Upcoming Classes has a "View full schedule →" link top-right
- Inner panel for the current class slot with prev/next arrows
