# Scalar display shader

`scalar_display.frag.qsb` is checked in so installed apps do not require a shader compiler.
Rebuild after editing the GLSL source, using the qsb executable shipped with PySide6:

```sh
.venv/lib/python3.13/site-packages/PySide6/qsb --qt6 --qsbversion 64 \
  -o src/voxplane/qml/shaders/scalar_display.frag.qsb \
  src/voxplane/qml/shaders/scalar_display.frag
```

The Qt 6.4 serialization target is readable by the supported Qt 6.9+ runtime.
The package includes desktop/ES GLSL, HLSL and Metal variants. The image provider
encodes scalar values as 24-bit RGB with validity alpha; nearest texture access
and manual decoding **before** bilinear interpolation avoid byte-carry artifacts.
Window clipping/inversion and the color LUT run after scalar interpolation.

The 2D controller requests an integer grid from Isotome when packing a texture.
The provider still exposes the affine origin and span. The QML binding divides
the span by 16,777,215 before sending the step to the shader. Restore the bytes
first, then multiply the assembled code by this step. A constant adjustment at
the final gray level would also shift fractional values near a window boundary.
Keep the fragment source, serialized shader and QML uniform binding together.
No display buffer replaces original measurement/QA pixels.

At aligned device-pixel centers the shader computes the difference between
grid positions with integer products. This avoids assigning a rounding error
to a missing neighbor at native resolution. The second interpolated value is
the missing weight. Reject more than 1e-5 and renormalize the valid samples
for smaller weights, matching the CPU renderer in Isotome.

The CPU image URL carries the target physical dimensions, bounded to 4096
per axis. This preserves odd widths on scaled screens where rounding a Qt
logical size first could force a second resize after windowing.

`tests/test_scalar_display.py` compares the rendered component with scalar-domain
reference pixels, including byte boundaries, padding, inversion and pseudocolor.
Normal offscreen tests cover the software path. To verify native Metal on macOS:

```sh
QT_QPA_PLATFORM=cocoa QT_QUICK_BACKEND=rhi QSG_RHI_BACKEND=metal \
  .venv/bin/python -m pytest tests/test_scalar_display.py -q
```

For a native X11 session with OpenGL, use the same reference test.

```sh
QT_QPA_PLATFORM=xcb QT_QUICK_BACKEND=rhi QSG_RHI_BACKEND=opengl \
  .venv/bin/python -m pytest tests/test_scalar_display.py -q
```

These runs assert that the shader is actually active. Keep uniform names clear
of GLSL built-ins. The translator renamed `imageSize` to `_imageSize`, so Qt
could not bind the grid dimensions by name on OpenGL. The rendering test checks
the resulting pixels and the portable test checks the packaged GLSL variants.
Fusion compositing, color images and supplemental overlays retain their
dedicated display path.
