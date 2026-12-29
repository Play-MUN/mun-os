# The console's module for a game's compositor and its tests. Built against the
# console's own Weston (deploy/build.sh), never the distribution's.
project('mun-compositor', 'c',
  version: '0.1.0',
  meson_version: '>=1.6',
  default_options: ['c_std=c17', 'warning_level=3', 'werror=true', 'buildtype=release'])

# As system headers: Weston's own do not pass -Wpedantic.
weston = dependency('weston', version: ['>=14.0', '<15'], include_type: 'system')
libweston = dependency('libweston-14', include_type: 'system')
wayland = dependency('wayland-server')
pixman = dependency('pixman-1')

core = files('src/clock.c', 'src/report.c')
session = files('src/mun-session.c')

module = shared_module('mun-session', core + session,
  name_prefix: '',
  gnu_symbol_visibility: 'hidden',
  dependencies: [weston, libweston, wayland, pixman],
  install: true,
  install_dir: get_option('libdir') / 'weston')

test('report', executable('test-report', core + files('tests/test_report.c'), include_directories: 'src'))

# The headers only: the functions of Weston it calls are the test's own.
headers = [weston.partial_dependency(compile_args: true, includes: true),
           libweston.partial_dependency(compile_args: true, includes: true)]
test('frames', executable('test-frames', core + session + files('tests/test_frames.c'),
  include_directories: 'src', dependencies: headers + [wayland, pixman]))

# In the console's own Weston, without a display: only where it is installed.
weston_program = find_program(weston.get_variable('prefix', default_value: '/usr') / 'bin' / 'weston', required: false)
if weston_program.found()
  protocols = dependency('wayland-protocols').get_variable('pkgdatadir')
  scanner = find_program('wayland-scanner')
  client_sources = files('tests/client.c')
  foreach protocol : ['stable/xdg-shell/xdg-shell', 'stable/presentation-time/presentation-time']
    foreach kind : [['client-header', '-client-protocol.h'], ['private-code', '-protocol.c']]
      client_sources += custom_target(protocol.split('/')[-1] + kind[1],
        input: protocols / protocol + '.xml', output: '@BASENAME@' + kind[1],
        command: [scanner, kind[0], '@INPUT@', '@OUTPUT@'])
    endforeach
  endforeach
  client = executable('test-client', client_sources, dependencies: dependency('wayland-client'))
  test('session', find_program('python3'), timeout: 60,
    args: [files('tests/test_session.py'), weston_program, module, client])
endif
