-- KOReader user patch: Ned's Morning Dispatch.
--
-- Every morning at WAKE_HOUR:WAKE_MIN (device-local time) the sleeping Kindle
-- wakes on its RTC alarm, gets Wi-Fi, downloads today's digest EPUB to a temp
-- file, checks it, swaps it in only if it is a valid EPUB, shows the new cover
-- on the sleep screen and goes back to sleep. When you wake the device in the
-- morning, the digest opens on page 1. If anything fails, yesterday's file is
-- kept untouched.
--
-- Install: copy to koreader/patches/ and restart KOReader.
-- Undo:    delete koreader/patches/2-morning-dispatch.lua and restart KOReader
--          (or create koreader/patches/.patches_disabled to disable all patches).
--
-- Flag files at the USB root (/mnt/us), no restart needed:
--   dispatch.nowake   - no scheduled wake (opening on wake still works)
--   dispatch.noopen   - don't auto-open the digest when you wake the device
--   dispatch.fasttest - wake 5 minutes after each sleep (testing only!)
--
-- The RTC-wake and Wi-Fi handling (Device.wakeup_mgr, the Screensaver.setup
-- hook, and the brief "wake to connect" step needed because the stock Kindle
-- framework won't join Wi-Fi in the screensaver state) is adapted from
-- koreader-live-sleepscreen by file99, MIT License:
-- https://github.com/file99/koreader-live-sleepscreen
-- Copyright (c) 2026 file99. Permission is hereby granted, free of charge, to
-- any person obtaining a copy of this software and associated documentation
-- files (the "Software"), to deal in the Software without restriction,
-- including without limitation the rights to use, copy, modify, merge,
-- publish, distribute, sublicense, and/or sell copies of the Software, and to
-- permit persons to whom the Software is furnished to do so, subject to the
-- following conditions: The above copyright notice and this permission notice
-- shall be included in all copies or substantial portions of the Software.
-- THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

------------------------------------------------------------------ CONFIG ----
local URL = "https://nsab46.github.io/morning-dispatch/digest.epub"
local DIR = "/mnt/us/dispatch"
local DOC = DIR .. "/morning-dispatch.epub"   -- fixed path KOReader opens
local COVER = DIR .. "/cover.png"             -- point the sleep screen here
local WAKE_HOUR, WAKE_MIN = 4, 55             -- device-local time
local RETRIES = { 15 * 60, 15 * 60 }          -- retry after 15 and 30 min
local OPEN_FROM_HOUR, OPEN_UNTIL_HOUR = 4, 12 -- auto-open window on wake
local MIN_BYTES = 100 * 1024
local NOWAKE_FILE = "/mnt/us/dispatch.nowake"
local NOOPEN_FILE = "/mnt/us/dispatch.noopen"
local FASTTEST_FILE = "/mnt/us/dispatch.fasttest"
--------------------------------------------------------------- END CONFIG ---

local Device = require("device")
local Screensaver = require("ui/screensaver")
local NetworkMgr = require("ui/network/manager")
local UIManager = require("ui/uimanager")
local ImageWidget = require("ui/widget/imagewidget")
local ScreenSaverWidget = require("ui/widget/screensaverwidget")
local Blitbuffer = require("ffi/blitbuffer")
local http = require("socket.http")
local socket = require("socket")
local socketutil = require("socketutil")
local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")

local Screen = Device.screen
local LOG = "morning-dispatch:"

local function exists(p) return lfs.attributes(p, "mode") == "file" end
local function today() return os.date("%Y-%m-%d") end

local function readAll(p)
    local f = io.open(p, "rb"); if not f then return nil end
    local d = f:read("*a"); f:close(); return d
end

-- A real EPUB: big enough, a zip, and its first entry declares the EPUB mimetype.
local function looksLikeEpub(p)
    local size = lfs.attributes(p, "size") or 0
    if size < MIN_BYTES then return false, "too small (" .. size .. " bytes)" end
    local f = io.open(p, "rb"); if not f then return false, "unreadable" end
    local head = f:read(120) or ""; f:close()
    if head:sub(1, 2) ~= "PK" then return false, "not a zip" end
    if not head:find("application/epub+zip", 1, true) then return false, "no epub mimetype" end
    return true
end

local function extractCover()
    local tmp = COVER .. ".part"
    os.execute(string.format("unzip -p '%s' OEBPS/cover.png > '%s' 2>/dev/null", DOC, tmp))
    local size = lfs.attributes(tmp, "size") or 0
    if size > 1000 then
        os.rename(tmp, COVER)
        logger.info(LOG, "cover updated")
    else
        os.remove(tmp)
        logger.info(LOG, "cover extract skipped")
    end
end

-- Forget the saved reading position so a new edition opens on page 1.
local function resetPosition()
    pcall(function()
        local DocSettings = require("docsettings")
        DocSettings:open(DOC):purge()
    end)
end

local new_edition = false

-- Download to DOC.part; replace DOC only if the result is a valid, different EPUB.
local function download()
    lfs.mkdir(DIR)
    if not (NetworkMgr:isWifiOn() and NetworkMgr:isConnected()) then
        logger.info(LOG, "Wi-Fi down, keeping current edition")
        return false
    end
    local tmp = DOC .. ".part"
    local fh = io.open(tmp, "wb")
    if not fh then logger.info(LOG, "cannot write", tmp); return false end
    socketutil:set_timeout(10, 90)
    local code = socket.skip(1, http.request({
        url = URL .. "?t=" .. os.time(), -- avoid stale caches
        method = "GET",
        sink = socketutil.file_sink(fh),
    }))
    socketutil:reset_timeout()
    pcall(function() fh:close() end)
    if code ~= 200 then
        os.remove(tmp)
        logger.info(LOG, "download failed:", tostring(code))
        return false
    end
    local ok, why = looksLikeEpub(tmp)
    if not ok then
        os.remove(tmp)
        logger.info(LOG, "download rejected:", why)
        return false
    end
    if exists(DOC) and readAll(tmp) == readAll(DOC) then
        os.remove(tmp)
        logger.info(LOG, "no new edition on the server yet")
        return true -- the fetch worked; nothing new
    end
    os.rename(tmp, DOC)
    resetPosition()
    extractCover()
    new_edition = true
    G_reader_settings:saveSetting("dispatch_fetched", today())
    logger.info(LOG, "new edition saved")
    return true
end

local function fetchedToday() return G_reader_settings:readSetting("dispatch_fetched") == today() end

---------------------------------------------------------- RTC scheduling ----
local wakeupCallback
local attempt = 0

local function secondsUntilWake()
    if exists(FASTTEST_FILE) then return 300 end
    local now = os.time()
    local t = os.date("*t", now)
    local target = os.time({ year = t.year, month = t.month, day = t.day, hour = WAKE_HOUR, min = WAKE_MIN, sec = 0 })
    -- the alarm must still be in the future when powerd commits it
    if target - now < 120 then
        target = os.time({ year = t.year, month = t.month, day = t.day + 1, hour = WAKE_HOUR, min = WAKE_MIN, sec = 0 })
    end
    return target - now
end

local function schedule(secs)
    if not Device.wakeup_mgr then
        logger.info(LOG, "no wakeup_mgr on this device; scheduled download disabled")
        return
    end
    Device.wakeup_mgr:removeTasks(nil, wakeupCallback)
    if exists(NOWAKE_FILE) then
        logger.info(LOG, "nowake flag present; not scheduling")
        return
    end
    secs = secs or secondsUntilWake()
    Device.wakeup_mgr:addTask(secs, wakeupCallback)
    logger.info(LOG, "next wake in", secs, "s at", os.date("%Y-%m-%d %H:%M", os.time() + secs))
end

---------------------------------------------- sleep-screen redraw/overlay ----
local overlay
local function showCover(mode)
    if overlay then UIManager:close(overlay); overlay = nil end
    if not exists(COVER) then return end
    local widget = ImageWidget:new({ file = COVER, file_do_cache = false, alpha = true,
        width = Screen:getWidth(), height = Screen:getHeight(), scale_factor = 0 })
    overlay = ScreenSaverWidget:new({ widget = widget, background = Blitbuffer.COLOR_WHITE, covers_fullscreen = true })
    overlay.modal = true
    overlay.dithered = true
    UIManager:show(overlay, mode or "full")
end

-- Decide the next alarm after a scheduled wake: a retry if the download
-- failed and retries are left, otherwise the next morning (nil).
local pending_secs -- consumed by the Screensaver.setup hook on re-suspend
local function planNext(ok)
    if ok then attempt = 0; return nil end
    if attempt < #RETRIES then
        attempt = attempt + 1
        logger.info(LOG, "retry", attempt, "in", RETRIES[attempt], "s")
        return RETRIES[attempt]
    end
    attempt = 0
    logger.info(LOG, "giving up for today; keeping current edition")
    return nil
end

-- Used when Wi-Fi came up while still in the screensaver state.
local function finishCycle(ok)
    local secs = planNext(ok)
    if ok and new_edition then pcall(showCover, "full") end
    schedule(secs)
end

local function safeDownload()
    local okp, res = pcall(download)
    if not okp then logger.info(LOG, "download error:", tostring(res)) end
    return okp and res or false
end

------------------------------------------- Wi-Fi while asleep ("dance") ----
local dance, dance_polls, dance_started = false, 0, 0
local dance_ended = 0 -- a screensaver close right after a dance is not a user wake
local danceResuspend
danceResuspend = function()
    if not dance then return end
    if os.time() - dance_started > 60 then dance = false; return end
    dance_polls = dance_polls + 1
    local state = Device.powerd.getPowerdState and Device.powerd:getPowerdState() or nil
    if state == "active" and NetworkMgr:isConnected() then
        logger.info(LOG, "Wi-Fi up after", dance_polls, "s awake")
        -- download while awake (Wi-Fi works now), then sleep again; the
        -- re-suspend arms the next alarm and shows the (new) cover
        local ok = safeDownload()
        pending_secs = planNext(ok) or false
        dance = false
        dance_ended = os.time()
        UIManager:scheduleIn(1, function() Device.powerd:toggleSuspend() end)
        return
    end
    if dance_polls >= 25 then
        dance = false
        logger.info(LOG, "Wi-Fi did not come up; back to sleep")
        pending_secs = planNext(false) or false
        if state == "active" then Device.powerd:toggleSuspend() end
        return
    end
    UIManager:scheduleIn(1, danceResuspend)
end

local last_essid
local function rememberEssid()
    if not NetworkMgr.getCurrentNetwork then return end
    local ok, nw = pcall(NetworkMgr.getCurrentNetwork, NetworkMgr)
    local ssid = ok and nw and (nw.ssid or nw.essid) or nil
    if ssid and ssid ~= "" then last_essid = ssid end
end

local function requestAssociation()
    if not (NetworkMgr.authenticateNetwork and last_essid) then return end
    pcall(NetworkMgr.authenticateNetwork, NetworkMgr, { ssid = last_essid })
end

local wifi_tries = 0
local waitForWifi
waitForWifi = function()
    if NetworkMgr:isWifiOn() and NetworkMgr:isConnected() then
        finishCycle(safeDownload())
        return
    end
    wifi_tries = wifi_tries + 1
    if wifi_tries >= 10 then
        logger.info(LOG, "quiet Wi-Fi failed; brief wake to connect")
        dance, dance_polls, dance_started = true, 0, os.time()
        pcall(showCover, "ui") -- keep the cover on screen while briefly awake
        UIManager:scheduleIn(1, danceResuspend)
        Device.powerd:toggleSuspend()
        UIManager:scheduleIn(1, function() pcall(function() Device.powerd:turnOffFrontlight() end) end)
        return
    end
    UIManager:scheduleIn(1, waitForWifi)
end

wakeupCallback = function()
    local ok, err = pcall(function()
        logger.info(LOG, "scheduled wake")
        if exists(NOWAKE_FILE) then return end
        if fetchedToday() and not exists(FASTTEST_FILE) then
            logger.info(LOG, "already have today's edition")
            schedule()
            return
        end
        wifi_tries = 0
        if NetworkMgr:isWifiOn() and NetworkMgr:isConnected() then
            finishCycle(safeDownload())
        else
            NetworkMgr:restoreWifiAsync()
            UIManager:scheduleIn(2, requestAssociation)
            UIManager:scheduleIn(1, waitForWifi)
        end
    end)
    if not ok then logger.info(LOG, "wake error, not rescheduling:", tostring(err)) end
end

------------------------------------------------------------- open on wake ----
local function openDigest()
    if exists(NOOPEN_FILE) or not exists(DOC) then return end
    local h = tonumber(os.date("%H"))
    if h < OPEN_FROM_HOUR or h >= OPEN_UNTIL_HOUR then return end
    if G_reader_settings:readSetting("dispatch_opened") == today() and not new_edition then return end
    local ReaderUI = require("apps/reader/readerui")
    local current = ReaderUI.instance and ReaderUI.instance.document and ReaderUI.instance.document.file
    if current == DOC then
        if not new_edition then
            G_reader_settings:saveSetting("dispatch_opened", today())
            return
        end
        -- new edition replaced the open file: close, reset position, reopen
        ReaderUI.instance:onClose()
        resetPosition()
    end
    new_edition = false
    G_reader_settings:saveSetting("dispatch_opened", today())
    logger.info(LOG, "opening digest")
    UIManager:nextTick(function() ReaderUI:showReader(DOC) end)
end

---------------------------------------------- catch-up on wake / start ----
-- If the 4:55 download didn't happen (KOReader wasn't running, no Wi-Fi, ...),
-- fetch today's edition when the device is woken or KOReader starts, then open.
local catching_up = false
local function catchUpThenOpen()
    if catching_up then return end
    local h = tonumber(os.date("%H"))
    local last_check = G_reader_settings:readSetting("dispatch_checked") or 0
    local need = h >= WAKE_HOUR and not fetchedToday() and (os.time() - last_check) > 3600
    if not need then pcall(openDigest); return end
    catching_up = true
    local tries = 0
    local function step()
        if NetworkMgr:isWifiOn() and NetworkMgr:isConnected() then
            local InfoMessage = require("ui/widget/infomessage")
            local msg = InfoMessage:new({ text = "Getting today's Dispatch…" })
            UIManager:show(msg)
            UIManager:forceRePaint()
            logger.info(LOG, "catch-up download")
            safeDownload()
            G_reader_settings:saveSetting("dispatch_checked", os.time())
            UIManager:close(msg)
            catching_up = false
            pcall(openDigest)
            return
        end
        tries = tries + 1
        if tries >= 20 then
            logger.info(LOG, "catch-up: no Wi-Fi, opening the edition I have")
            catching_up = false
            pcall(openDigest)
            return
        end
        UIManager:scheduleIn(1, step)
    end
    step()
end

-------------------------------------------------------------------- hooks ----
local orig_setup = Screensaver.setup
Screensaver.setup = function(self, ...)
    dance = false
    pcall(rememberEssid)
    local secs = pending_secs or nil -- false/nil = next morning
    pending_secs = nil
    pcall(schedule, secs)
    return orig_setup(self, ...)
end

local orig_close = Screensaver.close
Screensaver.close = function(self, ...)
    local in_dance = dance or (os.time() - dance_ended) < 30
    if overlay and not in_dance then UIManager:close(overlay); overlay = nil end
    if not in_dance then
        -- a user wake: open the digest shortly after the screensaver goes away
        UIManager:scheduleIn(1.5, function() pcall(catchUpThenOpen) end)
    end
    return orig_close(self, ...)
end

-- KOReader just started (e.g. after a reboot): same morning rule.
UIManager:scheduleIn(3, function() pcall(catchUpThenOpen) end)
logger.info(LOG, "loaded; local time", os.date("%Y-%m-%d %H:%M %Z"))
