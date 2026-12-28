#pragma once

#include "shapes.hpp"

namespace demiarch::cursor {

// Built-in shapes that take part in parametric morphs (#551).
bool is_parametric_shape(ShapeKind kind);

// True when a morph between a and b can be drawn parametrically.
// Default <-> Pointer keeps its own ring-and-dot path.
bool is_parametric_pair(ShapeKind a, ShapeKind b);

enum class ContourKind { Box, Lens, Lobe };

// One contour of a parametric ring, in the ring's local frame (long axis along y).
struct RingContour {
    ContourKind kind = ContourKind::Box;
    float hw  = 0.0f; // half width
    float hh  = 0.0f; // half height
    float r   = 0.0f; // corner radius (box) or tip radius (lens)
    float lr  = 0.0f; // lens base radius
    float ld  = 0.0f; // lens base offset
    float lobe = 0.0f;
    float ca = 1.0f, sa = 0.0f; // rotation into this contour's frame
};

// A prepared parametric morph frame. Build once per frame, then evaluate per sample.
struct ParametricMorph {
    RingContour outer_a, outer_b;
    RingContour inner_a, inner_b;
    float       mix_w = 0.0f; // weight of the b contours when the families differ
    bool        mixed = false;
    bool        has_inner = true;

    float core_size  = -10.0f; // half extent of the center core; <= 0 while hidden
    float core_round = 0.0f;
};

ParametricMorph make_parametric_morph(ShapeKind from, ShapeKind to, float t, float outline_w);

// Distance to the deforming ring body, without the center core.
float parametric_body_sdf(const ParametricMorph& m, float x, float y);
// Distance to the center core.
float parametric_core_sdf(const ParametricMorph& m, float x, float y);
// Body plus core. With visible_only, a hidden core (size <= 0) is left out.
float parametric_sdf(const ParametricMorph& m, float x, float y, bool visible_only = false);

} // namespace demiarch::cursor
