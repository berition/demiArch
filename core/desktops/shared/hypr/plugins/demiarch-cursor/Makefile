PLUGIN_NAME := demiarch-cursor
OUTPUT      := out/$(PLUGIN_NAME).so

CORE_SRCS   := src/palette.cpp src/shapes.cpp src/morph.cpp src/scaling.cpp src/rasterizer.cpp
PLUGIN_SRCS := $(CORE_SRCS) src/main.cpp
PLUGIN_OBJS := $(patsubst src/%.cpp, out/%.o, $(PLUGIN_SRCS))

CXX      ?= g++
CXXFLAGS ?= -O2 -Wall -Wextra

HYPR_CFLAGS := $(shell pkg-config --cflags hyprland pixman-1 libdrm 2>/dev/null | sed 's#-I\([^ ]*/hyprland\)\($$\| \)#-I\1 -I\1/src #g')

PLUGIN_CXXFLAGS := $(CXXFLAGS) -fPIC -std=c++23 $(HYPR_CFLAGS)
ifeq ($(CXX),g++)
    PLUGIN_CXXFLAGS += --no-gnu-unique
endif

CORE_CXXFLAGS := -O2 -std=c++20 -Wall -Wextra -Werror -Isrc

GEN_SRCS    := $(CORE_SRCS) src/xcursor_gen.cpp

.PHONY: all gen test clean

all: $(OUTPUT) gen

gen: out/demiarch-cursor-gen

out/demiarch-cursor-gen: $(GEN_SRCS)
	@mkdir -p $(dir $@)
	$(CXX) $(CORE_CXXFLAGS) $^ -o $@

$(OUTPUT): $(PLUGIN_OBJS)
	@mkdir -p $(dir $@)
	$(CXX) -shared $^ $(LDFLAGS) -o $@

out/%.o: src/%.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(PLUGIN_CXXFLAGS) -c $< -o $@

out/test_cursor_core: $(CORE_SRCS) tests/test_cursor_core.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CORE_CXXFLAGS) $^ -o $@

out/test_xcursor_gen: $(CORE_SRCS) tests/test_xcursor_gen.cpp out/demiarch-cursor-gen
	@mkdir -p $(dir $@)
	$(CXX) $(CORE_CXXFLAGS) $(CORE_SRCS) tests/test_xcursor_gen.cpp -o $@

test: out/test_cursor_core out/test_xcursor_gen
	./out/test_cursor_core
	./out/test_xcursor_gen

clean:
	$(RM) -r out
