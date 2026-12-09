# KANJIDIC2 reference data

`kanjidic2.xml` is third-party KANJIDIC2 character/reference data used by the Kanji generation and guard tools. This file is generated locally and intentionally gitignored.

Upstream: https://www.edrdg.org/kanjidic/kanjidic2.xml.gz

Recreate it with:

```sh
gzip -dc C:/Users/fhani/Documents/Code/WordSearch/data/raw/kanjidic2.xml.gz > tools/gen/data/kanjidic2.xml
```
