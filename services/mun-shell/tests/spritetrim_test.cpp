// Host-side checks of the trimming of sprites (src/spritetrim.h). What a box
// must hold is worked out here pixel by pixel, not by the code under test:
// every pixel that shows is in exactly one box, no box leaves its image, and
// a picture with little in it is drawn from little. Any C++20 compiler; no
// Qt. Run by `make check` (tests/Makefile here).
#include "spritetrim.h"

#include <cstdio>
#include <random>
#include <string>
#include <vector>

namespace {

using spritetrim::Box;

int g_passed = 0;
int g_failed = 0;

void check(const std::string &what, bool ok, const std::string &detail = {})
{
    if (ok) {
        ++g_passed;
    } else {
        ++g_failed;
        std::printf("FAIL %s%s%s\n", what.c_str(), detail.empty() ? "" : ": ", detail.c_str());
    }
}

// An image with two pixels of padding on each row, which are opaque: reading
// them as the image's would show.
struct Canvas {
    int width, height;
    std::vector<std::uint32_t> pixels;
    Canvas(int w, int h) : width(w), height(h), pixels(std::size_t((w + 2) * h), 0)
    {
        for (int y = 0; y < h; ++y)
            pixels[std::size_t(y * (w + 2) + w)] = pixels[std::size_t(y * (w + 2) + w + 1)] = 0xffffffffu;
    }
    std::uint32_t &at(int x, int y) { return pixels[std::size_t(y * (width + 2) + x)]; }
    void fill(const Box &box, std::uint32_t colour)
    {
        for (int y = box.y; y < box.y + box.height; ++y) {
            for (int x = box.x; x < box.x + box.width; ++x)
                at(x, y) = colour;
        }
    }
    spritetrim::Image image() const { return {pixels.data(), width + 2, width, height}; }
};

std::string text(const Box &box)
{
    return std::to_string(box.x) + "," + std::to_string(box.y) + " " + std::to_string(box.width) + "x" + std::to_string(box.height);
}

// Every pixel within `reach` of one that shows is in one box; none is in two;
// no box leaves the image. Returns the boxes' area.
long holds(const std::string &name, Canvas &canvas, const std::vector<Box> &boxes, int reach)
{
    std::vector<int> times(std::size_t(canvas.width * canvas.height), 0);
    long area = 0;
    bool within = true;
    for (const Box &box : boxes) {
        within &= box.width > 0 && box.height > 0 && box.x >= 0 && box.y >= 0 && box.x + box.width <= canvas.width
                  && box.y + box.height <= canvas.height;
        if (!within)
            break;
        area += long(box.width) * box.height;
        for (int y = box.y; y < box.y + box.height; ++y) {
            for (int x = box.x; x < box.x + box.width; ++x)
                ++times[std::size_t(y * canvas.width + x)];
        }
    }
    check(name + ": no box leaves the image", within);
    bool once = true, all = true;
    for (int y = 0; y < canvas.height && within; ++y) {
        for (int x = 0; x < canvas.width; ++x) {
            const int here = times[std::size_t(y * canvas.width + x)];
            once &= here <= 1;
            bool needed = false;
            for (int j = std::max(0, y - reach); j <= std::min(canvas.height - 1, y + reach); ++j) {
                for (int i = std::max(0, x - reach); i <= std::min(canvas.width - 1, x + reach); ++i)
                    needed |= (canvas.at(i, j) >> 24) != 0;
            }
            all &= !needed || here == 1;
        }
    }
    check(name + ": no pixel is drawn twice", once);
    check(name + ": every pixel that shows is drawn", all);
    return area;
}

} // namespace

int main()
{
    // One picture in an empty frame: its own box, and a pixel more around it
    // that stays within the part asked for.
    {
        Canvas canvas(64, 48);
        canvas.fill({10, 20, 5, 7}, 0x01000000u);      // the faintest there is
        check("a picture's own box", spritetrim::shown(canvas.image(), {0, 0, 64, 48}, 0) == Box{10, 20, 5, 7});
        check("a pixel more around it", spritetrim::shown(canvas.image(), {0, 0, 64, 48}, 1) == Box{9, 19, 7, 9});
        const Box cut = spritetrim::shown(canvas.image(), {10, 22, 3, 26}, 1);
        check("only of the part asked for", cut == Box{10, 22, 3, 6}, text(cut));
        check("a part with nothing in it is empty", spritetrim::shown(canvas.image(), {30, 0, 34, 48}, 1).width == 0);
    }

    // What hides what is under it: every pixel opaque, not one less.
    {
        Canvas canvas(9, 5);
        canvas.fill({0, 0, 9, 5}, 0xff102030u);
        check("a full picture hides what is under it", spritetrim::opaque(canvas.image()));
        canvas.at(8, 4) = 0xfe102030u;
        check("one pixel a little clear: it does not", !spritetrim::opaque(canvas.image()));
        check("no picture hides nothing", !spritetrim::opaque({}));
    }

    // A foreground: a band along the foot and one stem. Cells of 8 joined:
    // the stem's column (8 x 40, on whole cells) and the band (160 x 16).
    {
        Canvas canvas(160, 96);
        canvas.fill({0, 80, 160, 16}, 0xffffffffu);
        canvas.fill({40, 40, 8, 40}, 0xffffffffu);
        const std::vector<Box> boxes = spritetrim::pieces(canvas.image(), 8, 0, 256);
        const long area = holds("a foreground", canvas, boxes, 0);
        check("a foreground: nothing but its two shapes", boxes.size() == 2 && area == 160 * 16 + 8 * 40,
              std::to_string(boxes.size()) + " boxes, " + std::to_string(area));
    }

    check("an empty image: no box", spritetrim::pieces(Canvas(40, 40).image(), 8, 1, 256).empty());

    // Any picture: scattered marks of every size, at both ways of sampling,
    // and few boxes allowed.
    std::mt19937 random{7};
    for (int round = 0; round < 60; ++round) {
        const auto upTo = [&](int most) { return int(random() % unsigned(most)); };
        Canvas canvas(1 + upTo(200), 1 + upTo(150));
        for (int marks = 1 + upTo(30); marks > 0; --marks) {
            const int x = upTo(canvas.width), y = upTo(canvas.height);
            canvas.fill({x, y, 1 + upTo(std::min(40, canvas.width - x)), 1 + upTo(std::min(20, canvas.height - y))},
                        unsigned(1 + upTo(255)) << 24);
        }
        const int reach = round % 2;
        const std::size_t most = round % 3 == 0 ? 4 : 256;
        const std::vector<Box> boxes = spritetrim::pieces(canvas.image(), 8, reach, most);
        holds("picture " + std::to_string(round), canvas, boxes, reach);
        check("picture " + std::to_string(round) + ": within the boxes allowed", boxes.size() <= most, std::to_string(boxes.size()));
    }

    std::printf("sprite trim: %d passed, %d failed\n", g_passed, g_failed);
    return g_failed == 0 ? 0 : 1;
}
