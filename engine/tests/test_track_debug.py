"""Run the shipped Track Debug app with a player and a moving spectator focus."""
import csv
from pathlib import Path
import unittest

from test_weather_preview import LuaRuntime

APP = Path(__file__).resolve().parents[2] / 'src/acapp/TrackDebug/TrackDebug.lua'


@unittest.skipUnless(LuaRuntime, 'Optional LuaJIT test runtime not installed')
class TrackDebugTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.execute("""
            sim, cars, saved, script = {focusedCar=0}, {}, {}, {}
            for i=0,1 do
              local w = {suspensionTravel=0.1+i}
              cars[i] = {index=i, position={x=10+200*i,y=0,z=0}, speedKmh=30+i,
                acceleration={x=0,y=1+i,z=0}, wheels={[0]=w,w,w,w}}
            end
            function noop() end
            local function pressed(key)
              if action ~= key then return false end
              action = nil
              return true
            end
            ac = {ControlButton=function() return {pressed=function() return pressed('F10') end,control=noop} end,
              getSim=function() return sim end, getCar=function(i) return cars[i] end,
              FolderID={}, getFolder=function() return 'docs' end, getTrackID=function() return 'test' end,
              getPatchVersion=function() return 'test' end, getTrackDataFilename=function(s) return s end,
              ScreenshotFormat={}, makeScreenshot=function() screenshotFocus=sim.focusedCar end}
            ui = {KeyIndex={}, text=function(s) messages[#messages+1]=s end, textColored=noop,
              separator=noop, sameLine=noop, button=pressed}
            messages, rgbm = {}, noop
            io.createDir=noop
            io.load=function(name)
              if name=='map2lap_route.txt' then return 'anchor 46 14\\n0 0\\n1000 0' end
            end
            io.save=function(path,s) saved[path:match('[^/]+$')]=s end
            io.fileExists=function(path) return saved[path:match('[^/]+$')]~=nil end
            io.open=function(path)
              local name=path:match('[^/]+$')
              return {write=function(_,s) saved[name]=(saved[name] or '')..s end,close=noop}
            end
            function ticks(n) for i=1,n do script.update(0.02) end end
        """)
        self.lua.execute(APP.read_text(encoding='utf-8'))

    def rows(self, name):
        return list(csv.DictReader(self.lua.globals().saved[name].splitlines()))

    def test_key_marks_ten_seconds_before_and_five_after_on_the_same_ai(self):
        self.lua.execute("ticks(20); sim.focusedCar=1; ticks(620); action='F10'; ticks(1); sim.focusedCar=0; ticks(251)")
        mark, = self.rows('marks.csv')
        self.assertEqual((int(mark['car_index']), float(mark['x']), float(mark['route_m'])), (1, 210, 210))
        rows = self.rows('mark_01.csv')
        self.assertEqual({(r['x'], r['speed_kmh'], r['susp_fl']) for r in rows}, {('210.000', '31.0', '1.1000')})
        self.assertAlmostEqual(float(mark['time_s']) - float(rows[0]['time_s']), 10., delta=.025)
        self.assertAlmostEqual(float(rows[-1]['time_s']) - float(mark['time_s']), 5., delta=.025)
        self.assertEqual(self.lua.globals().screenshotFocus, 1)

    def test_window_mark_immediately_after_switch_and_missing_focus(self):
        self.lua.execute("ticks(100); sim.focusedCar=1; action='Mark'; windowMain(0.02); ticks(2)")
        self.assertIn('Route: 210 m', self.lua.eval("table.concat(messages, ' ')"))
        self.lua.execute("sim.focusedCar=-1; action='F10'; ticks(260)")
        self.assertEqual([float(r['route_m']) for r in self.rows('marks.csv')], [210, 10])
        self.assertEqual({float(r['x']) for r in self.rows('mark_01.csv')}, {210})
        self.assertEqual({float(r['x']) for r in self.rows('mark_02.csv')}, {10})

    def test_manual_recording_stays_with_its_starting_car(self):
        self.lua.execute("sim.focusedCar=1; ticks(1); action='Start recording'; windowMain(0.02); ticks(5);"
                         "sim.focusedCar=0; ticks(5); action='Stop recording'; windowMain(0.02)")
        self.assertEqual([float(r['x']) for r in self.rows('drive.csv')], [210.] * 10)
