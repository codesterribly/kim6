# HDR JPEG regression fixtures

These images contain synthetic asymmetric HDR gradients generated
for KIMng testing. They contain no private camera images.

Reference encoder: Google libultrahdr
Revision: c6fd15cdb2d05d3aaed84b817e4c4a274a4ce600

Primary image: 640 x 384.
Gain map: 160 x 96.

Representations:
- ISO 21496-1, grayscale gain map
- ISO 21496-1, RGB gain map
- Ultra HDR XMP
- Dual ISO/XMP

All eight orthogonal transformations of each fixture passed
the reference qualification using jpegtran perfect transforms,
inverse JPEG equivalence, metadata preservation, and independent
libultrahdr decoding with exact inverse HDR rendering.

Forward HDR rendering is not asserted to be pixel-identical.
