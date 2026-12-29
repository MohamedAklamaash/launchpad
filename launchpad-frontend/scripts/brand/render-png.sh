#!/usr/bin/env bash
# Renders the raster brand assets from the hand-authored SVGs with headless Chrome.
# Run from launchpad-frontend/: node scripts/brand/generate-logo.mjs && bash scripts/brand/render-png.sh
set -euo pipefail
CHROME="${CHROME:-google-chrome}"
B=public/brand
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

shot() { # name width height html-body background
  printf '<!doctype html><body style="margin:0;background:%s">%s' "$5" "$4" >"$TMP/$1.html"
  local try
  for try in 1 2 3 4 5; do
    "$CHROME" --headless=new --no-sandbox --disable-gpu --hide-scrollbars --default-background-color=00000000 \
      --force-device-scale-factor=1 --window-size=700,700 --screenshot="$TMP/$1.full.png" "file://$TMP/$1.html" >/dev/null 2>&1 && break
  done
  magick "$TMP/$1.full.png" -crop "$2x$3+0+0" +repage "$TMP/$1.png"
}
mark_svg() { sed -E 's/ width="[0-9]+" height="[0-9]+"/ width="100%" height="100%"/' "$B/launchpad-mark-light.svg"; }

# Email header lockup: opaque brand-ink band so it reads in light and dark clients, 2x of 160x40 css px.
LOCK="$(sed -E 's/ width="[0-9]+" height="[0-9]+"/ style="height:52px;width:auto;display:block"/' "$B/launchpad-lockup-dark.svg")"
shot lockup 320 80 "<div style='width:320px;height:80px;display:flex;align-items:center;justify-content:center'>$LOCK</div>" "#191511"
magick "$TMP/lockup.png" -strip -colors 64 PNG8:"$B/launchpad-email-logo-v1.png"

# Rounded-tile icons.
for s in 512 192 32; do
  shot "icon$s" "$s" "$s" "<div style='width:${s}px;height:${s}px'>$(mark_svg)</div>" transparent
done
cp "$TMP/icon512.png" public/icons/icon-512.png
cp "$TMP/icon192.png" public/icons/icon-192.png
# Full-bleed icons (platforms apply their own mask): apple touch 180, maskable 512 with the mark in the safe zone.
full() { # size scale file
  local inner=$(( $1 * $2 / 100 ))
  shot "full$1" "$1" "$1" "<div style='width:$1px;height:$1px;background:#191511;display:flex;align-items:center;justify-content:center'><div style='width:${inner}px;height:${inner}px'>$(mark_svg | sed -E 's/<rect width="24" height="24" rx="6" fill="#191511"\/>//')</div></div>" "#191511"
}
full 180 78; cp "$TMP/full180.png" app/apple-icon.png
full 512 60; cp "$TMP/full512.png" public/icons/maskable-512.png
magick "$TMP/icon32.png" \( "$TMP/icon192.png" -resize 16x16 \) -colors 256 app/favicon.ico
magick "$TMP/icon32.png" -resize 16x16 "$TMP/icon16.png"
magick "$TMP/icon16.png" "$TMP/icon32.png" app/favicon.ico
for f in public/icons/*.png app/apple-icon.png; do magick "$f" -strip "$f"; done
