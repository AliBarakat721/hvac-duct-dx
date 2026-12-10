# UI visual QA checklist

This checklist supplements the automated Qt offscreen tests. It is not considered
complete until the application has been opened and inspected on both Windows and
Fedora using a real desktop session.

## Windows

- [ ] Inspect at 100%, 125%, and 150% display scaling.
- [ ] Confirm SVG icons remain sharp and align vertically with button text.
- [ ] Open the ESP calculator and confirm Apply is disabled before a valid
      calculation; its icon must use the disabled palette and remain legible.
- [ ] Confirm warning, error, and information status icons align with their text.
- [ ] Resize the window so long warning messages wrap; icons must remain aligned
      and must not be clipped or detached from their message.
- [ ] Check the main workflow navigation, Room Designer toolbar, and export
      actions for clipping or excessive button width.

## Fedora

- [ ] Repeat the 100%, 125%, and 150% scaling checks in a GNOME session.
- [ ] Inspect both light and dark GTK/GNOME themes.
- [ ] Confirm icons remain legible against the application palette in both themes.
- [ ] Repeat the disabled Apply and long-warning checks.

## Disabled-action explanations

- [ ] Empty Room Designer: deletion, auto-distribution, DXF export, and Apply
      tooltips explain the missing selection or valid-room prerequisite.
- [ ] Duct Design: report export explains that a current connected-network
      calculation is required; a Cart snapshot is not presented as an authoritative
      report.
- [ ] CAD Import: report export explains that a current mapped-network result is
      required and that stale results must be rebuilt.

## Screenshot gate

After the Windows and Fedora checks pass, capture the real main application
window and add it under docs/images/. Update the README with that exact image.
Do not use a mockup, icon-sheet preview, or offscreen CI rendering as a substitute
for a desktop screenshot. Record the tested OS, theme, and display scale alongside
the capture.
