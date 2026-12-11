# driver.js (vendored)

The guided tour library behind js/tour.js. It is served from this folder, not from a CDN.

- **Package:** `driver.js` on npm, version 1.14.0 (released 2026-11-13), no dependencies
- **License:** MIT, as listed in the package metadata at https://registry.npmjs.org/driver.js/latest
- **Project:** https://driverjs.com
- **Files:** `driver.js.iife.js` (47,077 bytes) and `driver.css` (7,539 bytes), copied unchanged from
  https://cdn.jsdelivr.net/npm/driver.js@1.14.0/dist/ on 2026-12-11
- **SHA-256 (first 16 hex):** driver.js.iife.js `9ef0eb2b57694145`, driver.css `9b47907a54c76290`

The popover is themed in css/tour.css, not by editing driver.css. To upgrade, replace both files, update the
numbers above and tests/core/test_tour.py, and run the tours in a browser: js/tour.js relies on `driver.js.driver`,
`onPopoverRender`, `onNextClick`, `onDestroyed`, `isLastStep()` and `destroy()`.
