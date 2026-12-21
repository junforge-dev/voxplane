"""Protect VTK 9.5.2 volume rendering from degenerate proxy fragments."""


def guard_volume_rays(actor):
    # At a grazing edge of the volume box, interpolated texture coordinates
    # and the ray length can be NaN. Both exit comparisons in VTK's sampling
    # loop then stay false. Check once, before any mode samples the texture.
    # The box uses normalized coordinates; allow for edge roundoff. Test the
    # entry coordinate before VTK's jitter offset, not a later sample.
    hook = "//VTK::Shading::Init"
    check = """
if (any(isnan(ip_textureCoords)) ||
    any(greaterThan(abs(ip_textureCoords - vec3(0.5)), vec3(0.5001))) ||
    !(g_lengthStep > 0.0) || isinf(g_lengthStep) ||
    isnan(g_terminatePointMax) || isinf(g_terminatePointMax))
  {
  discard;
  }
"""
    actor.GetShaderProperty().AddFragmentShaderReplacement(hook, True, check + hook, False)
