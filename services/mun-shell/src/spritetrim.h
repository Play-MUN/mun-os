// spritetrim finds the part of an image that shows, so that a sprite is drawn
// without the empty pixels around it.
//
// A sprite's image is a rectangle, and most of a Shape motion's is empty: a
// plane of the foreground is a whole screen of which a fifth is a picture. A
// graphics unit still blends every empty pixel, screen over screen, and that
// is most of what such a scene costs to draw. Nothing seen depends on them:
// a pixel with no alpha leaves what is under it as it is.
//
// Images are premultiplied ARGB, 32 bits a pixel, alpha in the high byte
// (QImage::Format_ARGB32_Premultiplied); `stride` counts pixels. A box is
// within the image, or empty (no width). `reach` is how many pixels beyond
// its own a pixel's colour is spread by the way the image is sampled: 0 drawn
// at whole multiples of its size without smoothing, 1 otherwise.
//
// No Qt: checked on the host (tests/spritetrim_test.cpp).
#pragma once

#include <algorithm>
#include <cstdint>
#include <vector>

namespace spritetrim {

struct Box {
    int x = 0, y = 0, width = 0, height = 0;
    bool operator==(const Box &) const = default;
};

struct Image {
    const std::uint32_t *pixels = nullptr;
    int stride = 0, width = 0, height = 0;
};

inline bool shows(std::uint32_t pixel) { return (pixel >> 24) != 0; }

// The smallest box within `part` with every pixel of it that shows, and
// `reach` around it without leaving `part`; empty when nothing there shows.
inline Box shown(const Image &image, const Box &part, int reach)
{
    int left = part.x + part.width, right = part.x, top = part.y + part.height, bottom = part.y;
    for (int y = part.y; y < part.y + part.height; ++y) {
        const std::uint32_t *row = image.pixels + std::ptrdiff_t(y) * image.stride;
        for (int x = part.x; x < part.x + part.width; ++x) {
            if (!shows(row[x]))
                continue;
            left = std::min(left, x);
            right = std::max(right, x + 1);
            top = std::min(top, y);
            bottom = y + 1;
        }
    }
    if (left >= right)
        return {};
    left = std::max(part.x, left - reach);
    top = std::max(part.y, top - reach);
    right = std::min(part.x + part.width, right + reach);
    bottom = std::min(part.y + part.height, bottom + reach);
    return {left, top, right - left, bottom - top};
}

// Every pixel is fully opaque: nothing beneath the image shows.
inline bool opaque(const Image &image)
{
    for (int y = 0; y < image.height; ++y) {
        const std::uint32_t *row = image.pixels + std::ptrdiff_t(y) * image.stride;
        for (int x = 0; x < image.width; ++x) {
            if ((row[x] >> 24) != 0xff)
                return false;
        }
    }
    return image.width > 0 && image.height > 0;
}

// The whole image as boxes that do not overlap and hold every pixel that
// shows: the cells of `cell` pixels a side with something in them (or within
// `reach` of them), side by side joined along a row, and rows alike joined
// down. At most `most` boxes: an image of scattered pixels takes larger
// cells, up to the box of all that shows.
inline std::vector<Box> pieces(const Image &image, int cell, int reach, std::size_t most)
{
    const Box whole = shown(image, {0, 0, image.width, image.height}, reach);
    if (whole.width == 0)
        return {};
    for (; cell < std::max(whole.width, whole.height); cell *= 2) {
        std::vector<Box> boxes;
        std::vector<std::size_t> above, here;   // the boxes that end at this row's top; those of this row
        for (int y = whole.y; y < whole.y + whole.height && boxes.size() <= most; y += cell) {
            const int height = std::min(cell, whole.y + whole.height - y);
            here.clear();
            Box run;
            const auto close = [&] {
                if (run.width == 0)
                    return;
                const auto same = std::find_if(above.begin(), above.end(), [&](std::size_t i) {
                    return boxes[i].x == run.x && boxes[i].width == run.width;
                });
                if (same != above.end()) {
                    boxes[*same].height += height;
                    here.push_back(*same);
                } else {
                    here.push_back(boxes.size());
                    boxes.push_back(run);
                }
                run = {};
            };
            for (int x = whole.x; x < whole.x + whole.width; x += cell) {
                const int width = std::min(cell, whole.x + whole.width - x);
                // What shows in the cell or spreads into it.
                const int x0 = std::max(0, x - reach), y0 = std::max(0, y - reach);
                const Box around{x0, y0, std::min(image.width, x + width + reach) - x0,
                                 std::min(image.height, y + height + reach) - y0};
                if (shown(image, around, 0).width == 0) {
                    close();
                } else if (run.width == 0) {
                    run = {x, y, width, height};
                } else {
                    run.width += width;
                }
            }
            close();
            above = here;
        }
        if (boxes.size() <= most)
            return boxes;
    }
    return {whole};
}

} // namespace spritetrim
