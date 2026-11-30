# Watch-face collection sources

The seven files in [the collection](../collection/) are HK11 WF templates.
Open them under **Watch Faces → Face studio**. Use **Save PNG** on the
background, hands, or digit strip to reuse the prepared artwork.

| Face | Design | Artwork used |
| --- | --- | --- |
| Graphite Field | Charcoal field dial with independent hands and a warm seconds accent. An homage to the [Rolex Explorer 36](https://www.rolex.com/watches/explorer/m124270-0001). | Darkened brushed steel |
| Silver Studio | Warm silver dial, serif numerals, and a fine minute track. An homage to the [Junghans max bill Handaufzug](https://junghans.de/en/collection/watches-all/junghans-max-bill/max-bill-handaufzug/). | Warm-tinted brushed steel |
| Deep Current | Ocean dial with an outer minute scale and broad custom hands. An homage to the [Seiko 1965 Heritage Diver](https://www.seikowatches.com/us-en/products/prospex/special/1965_heritage/index). | Darkened ocean crop |
| Pocket LCD | Olive LCD field with custom bezel and seven-segment digits. An homage to the [Casio F-91W](https://www.casio.com/intl/watches/casio/product.F-91W-1/). | DSEG7 Classic Bold |
| Tideline | Original cream-on-teal digital face. | Tinted ocean crop |
| Dune Hour | Original warm digital face over a Namibian dune photo. | Tinted dune crop |
| Open Quarter | Cream analog dial and custom hands built around an open vector. | Reframed, hands-free Wikimedia clock dial |

Retail product photography and the [Watchy gallery](https://watchy.sqfmi.com/watchfaces/)
were references. The collection uses original layouts and artwork with no
retail brand marks or Watchy binaries.

## Credits and licences

- **metal010.jpg** is the color map from [Metal 010 by ambientCG](https://ambientcg.com/view?id=Metal010),
  [CC0](https://docs.ambientcg.com/license/). The templates tint and crop it.
- **ocean.jpg** is [Dark teal ocean waves by Hussain Badshah](https://unsplash.com/photos/dark-teal-ocean-waves-Eb229jUs9aA),
  used under the [Unsplash license](https://unsplash.com/license). The templates crop, tint and shade it.
- **dunes.jpg** is [Dark sand dunes under a hazy sky by NIR HIMI](https://unsplash.com/photos/dark-sand-dunes-under-a-hazy-sky-Nl8huOhdcQA),
  used under the [Unsplash license](https://unsplash.com/license). The template crops, tints and shades it.
- **quarter-dial.svg** is [Analogue clock face by Tkgd2007](https://commons.wikimedia.org/wiki/File:Analogue_clock_face.svg),
  [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). Open Quarter rasterizes and reframes the dial, and adds original hands.
- **DSEG7Classic-Bold.ttf** is from [DSEG v0.46 by keshikan](https://github.com/keshikan/DSEG/releases/tag/v0.46)
  under the SIL Open Font License 1.1. See the [bundled license](DSEG-LICENSE.txt).
  Pocket LCD rasterizes the digits into an HK11 strip.
- Other letters and digits are rasterized from Noto Sans and Noto Serif,
  sourced from the local Noto installation under the
  [SIL Open Font License](https://github.com/notofonts/noto-fonts/blob/main/LICENSE).

To regenerate the templates from the repository root, install the regular,
bold and serif Noto fonts and run:

```sh
uv run --locked --extra gui --python 3.12 python examples/watchfaces/build_collection.py
```

These designs reuse the existing digital and tiled analog layout parameters.
They were rendered and packetized offline. Their visible activation and appearance
on the physical watch remain unverified.
