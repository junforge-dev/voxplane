#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 dataRange; // source origin, value per code, window center, window width
    vec2 scalarGridSize;
    vec2 displaySize;
    float inverted;
    int windowFunction; // 0: LINEAR_EXACT, 1: LINEAR, 2: SIGMOID
};
layout(binding = 1) uniform sampler2D source;
layout(binding = 2) uniform sampler2D colorLut;
vec2 sampleScalar(vec2 p) {
    vec4 texel = texture(source, (clamp(p,vec2(0.0),scalarGridSize-1.0)+0.5)/scalarGridSize);
    // Recover exact bytes before combining them. Normalizing the 24-bit
    // code again loses the integer grid at some DICOM window boundaries.
    float code = dot(round(texel.rgb * 255.0), vec3(65536.0, 256.0, 1.0));
    // Interpolate the scalar sum and the missing weight separately. A
    // padding texel has no value, even when the source minimum is nonzero.
    return vec2((dataRange.x+code*dataRange.y)*texel.a, 1.0-texel.a);
}
void main() {
    // Rasterized UVs can miss exact destination pixel centers by a few ulps.
    // Recover the center on aligned axes, preserving genuinely fractional
    // positions during rotation and subpixel panning.
    vec2 physical = qt_TexCoord0 * displaySize;
    vec2 center = floor(physical) + 0.5;
    vec2 tolerance = min(vec2(0.002), displaySize * 0.0000005);
    vec2 position = qt_TexCoord0 * scalarGridSize;
    vec2 nearest = floor(position);
    vec2 offset = position - (nearest + 0.5);
    // An aligned source center must have zero weight for the next texel.
    // Compute the difference in doubled integer coordinates before division.
    // Separate the fractional size and bound both products to signed 32 bits.
    if (all(lessThan(displaySize * scalarGridSize, vec2(1.0e9)))) {
        ivec2 gap = ivec2(2.0 * center) * ivec2(scalarGridSize)
                  - ivec2(2.0 * nearest + 1.0) * ivec2(displaySize);
        vec2 aligned = (0.5 * vec2(gap) - (nearest + 0.5) * fract(displaySize)) / displaySize;
        offset = mix(aligned, offset, step(tolerance, abs(physical - center)));
    }
    vec2 p = nearest + floor(offset), f = fract(offset);
    vec2 a=sampleScalar(p), b=sampleScalar(p+vec2(1.0,0.0));
    vec2 c=sampleScalar(p+vec2(0.0,1.0)), d=sampleScalar(p+vec2(1.0,1.0));
    vec2 sampled = mix(mix(a,b,f.x),mix(c,d,f.x),f.y);
    float delta = sampled.x / max(1.0 - sampled.y, 0.99999) - dataRange.z;
    float width = dataRange.w;
    float index;
    if (windowFunction == 2) {
        float z = (inverted > 0.5 ? -4.0 : 4.0) * delta / width;
        float e = exp(-min(abs(z), 80.0));
        float tail = 255.0 * e / (1.0 + e);
        // Quantize the bright tail without subtracting it from 1 in float32.
        // The CPU denominator rounds to 1 once exp(-z) <= 2^-53.
        index = z > 0.0 ? (z >= 36.7368 ? 255.0 : 255.0 - ceil(tail)) : floor(tail);
    } else {
        if (windowFunction == 1) {
            // The discontinuous width-1 window uses source samples on the CPU.
            width = max(width - 1.0, 0.000001);
            delta += 0.5;
        }
        float distance = width / 2.0 + (inverted > 0.5 ? -delta : delta);
        // A constant bias can move real fractional samples across a boundary.
        index = floor(clamp(distance, 0.0, width) * 255.0 / width);
    }
    if (sampled.y > 0.00001) index=0.0;
    fragColor = texture(colorLut,vec2((index+0.5)/256.0,0.5))*qt_Opacity;
}
