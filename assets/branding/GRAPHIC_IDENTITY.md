# FPL VORTEX graphic identity

All static broadcast graphics use the owner-supplied green-and-gold landscape master artwork:

`assets/branding/file_00000000086c81f9a74e655be7455c0c.png`

The original artwork is the visual source of truth. Renderers must preserve its
brand identity and must not replace it with unrelated stock art or generated
logos. The landscape master is used for transfer, injury, suspension, press
conference and tactical graphics. The separate vertical asset remains reserved
for explicitly requested vertical formats.

## Premium palette

| Token | Hex | Role |
|---|---|---|
| Deep VORTEX purple | `#37003C` | Brand anchor, panels and atmosphere |
| Electric cyan | `#04F5FF` | Primary highlight, dividers and data focus |
| VORTEX mint | `#00FF87` | Positive / transfer accent |
| Champagne | `#D6B56D` | Premium secondary accent |
| Coral | `#FF6978` | Injury / availability semantics |
| Soft white | `#F8F6FA` | Primary typography |
| Muted lavender | `#BEB8C7` | Supporting typography |

Category accents remain semantic, but the approved master artwork, typography
and restrained cyan/mint/champagne accents keep the whole graphics system
visually coherent. Use the shared constants in `src/rendering/brand.py`;
do not introduce one-off neon palettes in individual renderers.

## Rendering constraints

- Preserve verified player portraits and official club crests; never substitute
  unrelated imagery.
- Keep source, data-check time and account attribution legible.
- Do not render a fallback if the required master artwork is missing.
- Keep 4K master output and existing verification/publication gates unchanged.
