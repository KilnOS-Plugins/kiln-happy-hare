-- SPDX-License-Identifier: GPL-3.0-or-later
-- ifs-calibrate: the touch screen's part of the happy-hare plugin's
-- IFS_CALIBRATE (extras/ifs_calibrate.py). It follows printer.ifs_calibrate
-- and draws the IFS at work: spools that spin while their slot moves, the
-- selector sliding to the slot, filament flowing through the tube (forward
-- when loading, back when unloading, to and fro for the gear test), the
-- nozzle glowing while it heats, purge drops, the blade, and a progress ring
-- that ends in a check mark and a burst.

local FRAME_MS = 33
local DT = FRAME_MS / 1000

-- Subjects (XML binds to these)
local headline = helix.subject.string("headline", "Checking...")
local step_text = helix.subject.string("step_text", "")
local start_text = helix.subject.string("start_text", "Calibrate")
local ui_state = helix.subject.int("ui_state", 0)
local info_step_text = helix.subject.string("info_step_text", "")
local info_what_text = helix.subject.string("info_what_text", "")
local info_slots_text = helix.subject.string("info_slots_text", "")
local mat_text = helix.subject.string("mat_text", "")
local mat_temps_text = helix.subject.string("mat_temps_text", "")

local scene = helix.canvas("scene")
local badge = helix.canvas("badge")
local results = helix.ui.table("results", {
    columns = {{title = "Slot", width = 10}, {title = "Last correction", width = 40},
               {title = "Rotation dist.", width = 26}, {title = "Tube"}},
})

-- Printer state
local cal = nil          -- printer.ifs_calibrate, nil when the plugin isn't running
local mmu = {}
local vars = {}          -- printer.save_variables: Happy Hare's saved calibration
local ext = {temperature = 0, target = 0}
local warned = false
local overlay = nil

-- Animation state
local t = 0
local fill = 0           -- how much of the tube holds filament, 0..1
local prog = 0           -- eased progress
local cam = 0            -- selector position, in slots
local spin = {0, 0, 0, 0}
local celebrate = nil    -- seconds since done, while it plays
local shake = nil        -- seconds since a failure, while it plays
local frame_timer = nil
local last_state = nil

-------------------------------------------------------------------------------
-- Words

-- What each step does, for the info dialog
local PHASE_HINT = {
    starting = "Homing and getting ready.",
    heating = "Heating the nozzle to the slot's material temperature for the load and the purge.",
    loading = "Loading the slot to the nozzle and purging.",
    pulling = "The cam lets go and the extruder alone pushes the filament through the nozzle at 3 mm/s, while the slot's wheel is timed.",
    cutting = "Cutting the filament and parking it near the toolhead.",
    unloading = "Unloading the toolhead.",
    gear = "The gear alone pushes the loose filament at the same speed, three times, after pulling it back fast; the runs must agree. Gear speed over extruder speed is the correction.",
    bowden = "Measuring the tube: a fast move, then on until the strand stops at the extruder's gears.",
    checking = "Gear and extruder together: the wheel must turn as fast as with the extruder alone.",
    done = "Done. The gear feeds as much as the extruder uses.",
    failed = "Stopped. Nothing from the failed slot was saved.",
    aborted = "Stopped. Slots finished before the stop were saved.",
}

-- One line each: the screen has room for no more
local PHASE_SHORT = {
    starting = "getting ready",
    heating = "heating",
    loading = "loading",
    pulling = "extruder run",
    cutting = "cut and unload",
    unloading = "unloading",
    gear = "gear runs",
    bowden = "measuring the tube",
    checking = "synced check",
}

local function state_num(s)
    if s == "running" then return 1 end
    if s == "done" then return 2 end
    if s == "failed" or s == "aborted" then return 3 end
    return 0
end

local function cap(s)
    if not s or s == "" then return "" end
    return s:sub(1, 1):upper() .. s:sub(2)
end

local function correction(ratio, err)
    local t = string.format("%+.2f%%", (ratio - 1) * 100)
    if err then t = t .. string.format(" +/- %.2f%%", err * 100) end
    return t
end

local info = nil          -- the open info dialog

local function update_info()
    if not cal then
        info_step_text:set("Happy Hare isn't running: enable the happy-hare plugin in Settings > Plugins.")
        info_what_text:set("")
        info_slots_text:set("")
        return
    end
    local st = cal.state or "idle"
    info_step_text:set(cal.message and cal.message ~= "" and cap(cal.message) or "Idle.")
    local key = (st == "running") and cal.phase or st
    info_what_text:set(PHASE_HINT[key] or "")
    local lines = {}
    local res = cal.results or {}
    local recs = vars.ifs_hh_slots or {}
    local rds = vars.mmu_ifs_gear_rotation_distances or {}
    for s = 0, 3 do
        local r = res[tostring(s)] or {}
        local rec = recs[tostring(s)]
        local rd = type(rds[s + 1]) == "number" and string.format("%.4f", rds[s + 1]) or "--"
        local bls = vars.mmu_ifs_bowden_lengths
        local tube = (type(bls) == "table" and type(bls[s + 1]) == "number")
            and string.format(", tube %.1f mm", bls[s + 1]) or ""
        local line
        if r.ratio then
            line = string.format("Slot %d: %s now, rotation distance %s -> %s", s + 1,
                correction(r.ratio, r.uncertainty), tostring(r.rd_before or "?"), tostring(r.rd or rd))
        elseif r.error then
            line = string.format("Slot %d: %s", s + 1, r.error)
        elseif type(rec) == "table" and rec.ratio then
            line = string.format("Slot %d: %s on %s, rotation distance %s", s + 1,
                correction(rec.ratio, rec.error), tostring(rec.date or "?"), rd)
        else
            line = string.format("Slot %d: not measured, rotation distance %s", s + 1, rd)
        end
        lines[#lines + 1] = line .. tube
    end
    if cal.check then
        lines[#lines + 1] = string.format("Check: the gear feeds %+.2f%% against the extruder", cal.check)
    end
    info_slots_text:set(table.concat(lines, "\n"))
end

local function update_words()
    if not cal then
        headline:set("Happy Hare isn't running")
        step_text:set("Happy Hare isn't running: enable it in Settings > Plugins")
        ui_state:set(0)
        return
    end
    local st = cal.state or "idle"
    ui_state:set(state_num(st))
    if st == "running" then
        local slot = (cal.slot or -1) >= 0 and (" slot " .. (cal.slot + 1)) or ""
        headline:set(string.format("Calibrating%s, %d%%", slot, math.floor((cal.progress or 0) * 100 + 0.5)))
    elseif cal.calibrated and cal.calibrated ~= "" then
        headline:set("Calibrated " .. cal.calibrated)
    else
        headline:set("Not calibrated. Tap to calibrate.")
    end
    local tube = ""
    if st == "idle" then
        if cal.calibrated and cal.calibrated ~= "" then
            step_text:set("Calibrated " .. cal.calibrated .. tube)
        else
            step_text:set("Not fully calibrated" .. tube)
        end
    elseif st == "running" then
        local what = PHASE_SHORT[cal.phase] or cal.phase or ""
        if cal.phase == "heating" and (ext.target or 0) > 0 then
            what = string.format("heating to %d C", math.floor(ext.target + 0.5))
        end
        if cal.phase == "checking" or (cal.slot or -1) < 0 then
            step_text:set(cap(what))
        else
            step_text:set(string.format("Slot %d: %s", cal.slot + 1, what))
        end
    elseif st == "done" then
        step_text:set(cal.check and string.format("Done, check %+.2f%%%s", cal.check, tube) or ("Done" .. tube))
    else
        step_text:set(cap(st) .. ": " .. (cal.message or ""))
    end
    start_text:set(st == "done" and "Calibrate again" or (st == "idle" and "Calibrate" or "Try again"))
    if info then update_info() end
end


-- Each slot: this run's result while it has one, else the last saved
-- (ifs_hh_slots, written by IFS_CALIBRATE) and Happy Hare's saved
-- rotation_distance: the calibration as it stands, without measuring
local function update_table()
    local rows = {}
    local res = cal and cal.results or {}
    local rds = vars.mmu_ifs_gear_rotation_distances or {}
    local recs = vars.ifs_hh_slots or {}
    for s = 0, 3 do
        local r = res[tostring(s)] or {}
        local rec = recs[tostring(s)]
        local vs, rd, tube = "not measured", "--", "--"
        if type(rds[s + 1]) == "number" then rd = string.format("%.4f", rds[s + 1]) end
        local bls = vars.mmu_ifs_bowden_lengths
        if type(bls) == "table" and type(bls[s + 1]) == "number" then
            tube = string.format("%.0f mm", bls[s + 1])
        end
        if r.ratio then
            vs = correction(r.ratio, r.uncertainty) .. " (now)"
            if r.rd then rd = string.format("%s -> %s", tostring(r.rd_before or "?"), tostring(r.rd)) end
        elseif r.error then
            vs = r.error
        elseif type(rec) == "table" and rec.ratio then
            vs = correction(rec.ratio, rec.error)
        end
        rows[#rows + 1] = {key = tostring(s), tostring(s + 1), vs, rd, tube}
    end
    results:set_rows(rows)
end

-------------------------------------------------------------------------------
-- Drawing helpers

local function clamp(x, a, b) return math.max(a, math.min(b, x)) end
local function ease(cur, target, rate) return cur + (target - cur) * clamp(DT * rate, 0, 1) end

local function arc(c, cx, cy, r, a1, a2, opts)
    -- Degrees clockwise from 3 o'clock; a full turn as two halves
    if a2 - a1 >= 359.5 then
        c:arc(cx, cy, r, 0, 180, opts)
        c:arc(cx, cy, r, 180, 360, opts)
        return
    end
    if a2 - a1 < 0.5 then return end
    c:arc(cx, cy, r, a1 % 360, a2 % 360, opts)
end

-- Outlines are drawn with arcs and lines: HelixScreen's canvas fills a rect
-- or circle given only a border with white (lv_draw_rect_dsc_init's opaque
-- default background)
local function ring(c, cx, cy, r, color, width, opa)
    c:arc(cx, cy, r, 0, 180, {color = color, width = width, opa = opa or 100})
    c:arc(cx, cy, r, 180, 360, {color = color, width = width, opa = opa or 100})
end

local function outline(c, x, y, w, h, color, width)
    c:polyline({x, y, x + w, y, x + w, y + h, x, y + h, x, y}, {color = color, width = width})
end

local function text_center(c, x, y, s, font, color)
    local w = helix.ui.text_width(s, font)
    c:text(x - w / 2, y, s, {font = font, color = color})
end

-- The tube: a cubic curve sampled once per size, walked by arc length
local tube = {pts = {}, len = {}, total = 1, w = 0, h = 0}

local function build_tube(x0, y0, x1, y1, x2, y2, x3, y3)
    local pts, len, total = {}, {0}, 0
    local px, py
    for i = 0, 48 do
        local u = i / 48
        local a, b, cc, d = (1 - u) ^ 3, 3 * (1 - u) ^ 2 * u, 3 * (1 - u) * u ^ 2, u ^ 3
        local x = a * x0 + b * x1 + cc * x2 + d * x3
        local y = a * y0 + b * y1 + cc * y2 + d * y3
        if px then
            total = total + math.sqrt((x - px) ^ 2 + (y - py) ^ 2)
            len[#len + 1] = total
        end
        pts[#pts + 1] = {x, y}
        px, py = x, y
    end
    tube.pts, tube.len, tube.total = pts, len, math.max(total, 1)
end

local function tube_at(s)
    local want = clamp(s, 0, 1) * tube.total
    local len, pts = tube.len, tube.pts
    for i = 2, #len do
        if len[i] >= want then
            local f = (want - len[i - 1]) / math.max(len[i] - len[i - 1], 0.001)
            local a, b = pts[i - 1], pts[i]
            return a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f
        end
    end
    local p = pts[#pts]
    return p[1], p[2]
end

local function tube_points(s_from, s_to)
    local flat = {}
    local n = math.max(2, math.floor((s_to - s_from) * 48) + 1)
    for i = 0, n - 1 do
        local x, y = tube_at(s_from + (s_to - s_from) * i / (n - 1))
        flat[#flat + 1] = x
        flat[#flat + 1] = y
    end
    return flat
end

-- What each phase does to the filament: target fill and flow speed
local function phase_motion(phase)
    if phase == "loading" then return 1, 1.6 end
    if phase == "pulling" or phase == "checking" then return 1, 0.5 end
    if phase == "cutting" then return fill, 0 end
    if phase == "unloading" then return 0, -1.6 end
    if phase == "gear" then
        local o = math.sin(t * 2.2)
        return 0.22 + 0.16 * o, 1.2 * math.cos(t * 2.2)
    end
    if phase == "bowden" then
        local o = math.sin(t * 0.9)
        return 0.55 + 0.45 * o, 1.4 * math.cos(t * 0.9)
    end
    if phase == "heating" or phase == "starting" then return fill, 0 end
    if phase == "done" then return 0, 0 end
    return (mmu.filament_pos == 10) and 1 or 0, 0
end

local function slot_color(s)
    local res = cal and cal.results and cal.results[tostring(s)]
    if res and res.error then return "danger" end
    if res and res.rd then return "success" end
    if cal and cal.state == "running" and cal.slot == s then return "primary" end
    local gs = mmu.gate_status
    if gs and gs[s + 1] and gs[s + 1] ~= 0 then return "text" end
    return "text_subtle"
end

-------------------------------------------------------------------------------
-- The progress ring (the scene's and the tile's)

local function draw_ring(c, cx, cy, r, width)
    local st = cal and cal.state or "idle"
    local color = "primary"
    if st == "done" then color = "success" elseif st == "failed" or st == "aborted" then color = "danger" end
    local calibrated = cal and cal.calibrated and cal.calibrated ~= ""
    local dx = 0
    if shake then dx = math.sin(shake * 40) * 6 * math.max(0, 1 - shake / 0.6) end
    cx = cx + dx
    ring(c, cx, cy, r, "border", width, 70)
    if st == "running" or st == "done" then
        arc(c, cx, cy, r, 270, 270 + 360 * prog, {color = color, width = width})
    end
    if st == "running" then
        -- A comet chasing round the ring
        local a = (t * 220) % 360
        arc(c, cx, cy, r + width * 0.9, a, a + 50, {color = "info", width = math.max(2, width / 2), opa = 60})
        arc(c, cx, cy, r + width * 0.9, a + 50, a + 80, {color = "info", width = math.max(1, width / 3), opa = 25})
        local pct = string.format("%d%%", math.floor(prog * 100 + 0.5))
        text_center(c, cx, cy - r * 0.32, pct, r > 30 and "heading" or "small", "text")
    elseif st == "done" or (st == "idle" and calibrated) then
        -- The check mark, drawn stroke by stroke as the celebration starts
        local k = celebrate and clamp(celebrate / 0.6, 0, 1) or 1
        local ax, ay = cx - r * 0.42, cy + r * 0.02
        local bx, by = cx - r * 0.1, cy + r * 0.32
        local ex, ey = cx + r * 0.45, cy - r * 0.3
        local mark = calibrated and "success" or color
        local k1 = clamp(k * 2, 0, 1)
        c:line(ax, ay, ax + (bx - ax) * k1, ay + (by - ay) * k1, {color = mark, width = math.max(3, width)})
        if k > 0.5 then
            local k2 = (k - 0.5) * 2
            c:line(bx, by, bx + (ex - bx) * k2, by + (ey - by) * k2, {color = mark, width = math.max(3, width)})
        end
        if st == "idle" then
            arc(c, cx, cy, r, 0, 360, {color = "success", width = width})
        end
    elseif st == "failed" or st == "aborted" then
        local d = r * 0.35
        c:line(cx - d, cy - d, cx + d, cy + d, {color = "danger", width = math.max(3, width)})
        c:line(cx - d, cy + d, cx + d, cy - d, {color = "danger", width = math.max(3, width)})
    else
        -- Not calibrated: a breathing warning mark
        local o = 55 + 45 * math.sin(t * 3)
        arc(c, cx, cy, r, 0, 360, {color = "warning", width = width, opa = o})
        c:line(cx, cy - r * 0.45, cx, cy + r * 0.12, {color = "warning", width = math.max(3, width)})
        c:circle(cx, cy + r * 0.38, math.max(2, width * 0.6), {fill = "warning"})
    end
    -- The burst when it completes
    if celebrate and celebrate < 1.4 then
        local f = celebrate / 1.4
        local colors = {"success", "primary", "warning", "info"}
        for i = 0, 15 do
            local a = (i / 16) * 2 * math.pi + f * 0.6
            local r1 = r * (1.12 + f * 0.5)
            local r2 = r1 + r * 0.25 * (1 - f)
            c:line(cx + math.cos(a) * r1, cy + math.sin(a) * r1, cx + math.cos(a) * r2, cy + math.sin(a) * r2,
                {color = colors[i % 4 + 1], width = 3, opa = math.floor(100 * (1 - f))})
            if i % 2 == 0 then
                c:circle(cx + math.cos(a + 0.2) * r1 * 1.1, cy + math.sin(a + 0.2) * r1 * 1.1,
                    3 * (1 - f) + 1, {fill = colors[(i + 1) % 4 + 1], opa = math.floor(90 * (1 - f))})
            end
        end
    end
end

-------------------------------------------------------------------------------
-- The scene

local function draw_scene()
    local w, h = scene:size()
    if w < 40 or h < 40 then return end
    local c = scene
    local phase = cal and cal.phase or "idle"
    local running = cal and cal.state == "running"
    local active = cal and cal.slot or -1

    -- Layout
    local pad = math.floor(math.min(w, h) * 0.05)
    local R = math.floor(math.min(h * 0.2, w * 0.09))
    local rcx, rcy = w - R - pad - 6, R + pad + 6
    local bx, by = pad, math.floor(h * 0.48)
    local bw, bh = math.floor(w * 0.36), math.floor(h * 0.4)
    local sr = math.floor(math.min(bw / 9.5, h * 0.15))
    local tx, ty = math.floor(w * 0.68), math.floor(h * 0.3)
    local tw, th = math.floor(w * 0.08), math.floor(h * 0.3)
    local nozzle_y = ty + th + math.floor(h * 0.07)

    if tube.w ~= w or tube.h ~= h then
        build_tube(bx + bw, by + bh * 0.55, bx + bw + w * 0.18, by + bh * 0.55,
                   tx + tw / 2, ty - h * 0.35, tx + tw / 2, ty + 4)
        tube.w, tube.h = w, h
    end

    -- Motion
    local target, speed = phase_motion(phase)
    local follow = 2.2
    if phase == "gear" or phase == "bowden" then follow = 8 end
    fill = ease(fill, target, follow)
    local slot_x = function(s) return bx + bw * (s + 0.5) / 4 end
    if active >= 0 then cam = ease(cam, active, 4) end
    for s = 0, 3 do
        if running and s == active and speed ~= 0 then
            spin[s + 1] = spin[s + 1] + speed * DT * 3
        end
    end

    -- IFS body
    c:rect(bx, by, bw, bh, {fill = "elevated_bg", border = "border", border_width = 2, radius = 10})
    local track_y = by + bh * 0.3
    c:line(bx + 10, track_y, bx + bw - 10, track_y, {color = "border", width = 3})
    local cx = bx + bw * (cam + 0.5) / 4
    c:rect(cx - sr * 0.7, track_y - 7, sr * 1.4, 14,
        {fill = running and "primary" or "text_muted", radius = 4})
    -- The slot's path to the exit
    if running and active >= 0 then
        c:line(slot_x(active), track_y + 7, slot_x(active), by + bh * 0.55, {color = "primary", width = 3, opa = 70})
        c:line(slot_x(active), by + bh * 0.55, bx + bw, by + bh * 0.55, {color = "primary", width = 3, opa = 70})
    end

    -- Spools above the IFS
    for s = 0, 3 do
        local sx, sy = slot_x(s), by - sr - 6
        local col = slot_color(s)
        local breathe = 100
        if not running and not (cal and cal.calibrated ~= "") then
            breathe = math.floor(70 + 30 * math.sin(t * 2 + s))
        end
        ring(c, sx, sy, sr, col, 3, breathe)
        c:circle(sx, sy, sr * 0.28, {fill = col, opa = breathe})
        local a0 = spin[s + 1]
        for k = 0, 2 do
            local a = a0 + k * 2 * math.pi / 3
            c:line(sx + math.cos(a) * sr * 0.3, sy + math.sin(a) * sr * 0.3,
                   sx + math.cos(a) * sr * 0.88, sy + math.sin(a) * sr * 0.88,
                   {color = col, width = 2, opa = breathe})
        end
        local label = tostring(s + 1)
        text_center(c, sx, by + bh * 0.62, label, "small", s == active and running and "primary" or "text_muted")
    end

    -- The tube, then the filament in it, then the flow
    c:polyline(tube_points(0, 1), {color = "border", width = 12})
    c:polyline(tube_points(0, 1), {color = "card_bg", width = 7})
    if fill > 0.01 then
        c:polyline(tube_points(0, fill), {color = "primary", width = 4})
        if speed ~= 0 then
            for k = 0, 9 do
                local s = ((k / 10) + t * speed * 0.12) % 1
                if s < fill then
                    local x, y = tube_at(s)
                    c:circle(x, y, 3, {fill = "text", opa = 80})
                end
            end
        end
    end

    -- Toolhead
    c:rect(tx, ty, tw, th, {fill = "elevated_bg", border = "border", border_width = 2, radius = 6})
    local ncx = tx + tw / 2
    c:polyline({ncx - tw * 0.3, ty + th, ncx + tw * 0.3, ty + th, ncx, nozzle_y, ncx - tw * 0.3, ty + th},
        {color = "text_muted", width = 2, fill = "text_muted", fill_opa = 100, baseline = ty + th})
    -- Heat: the glow grows with the temperature and pulses while heating
    local target_t = ext.target or 0
    if target_t > 0 or (ext.temperature or 0) > 60 then
        local k = clamp((ext.temperature or 0) / math.max(target_t, 200), 0, 1)
        local pulse = (phase == "heating") and (0.5 + 0.5 * math.sin(t * 6)) or 0.3
        local col = k > 0.95 and "danger" or "warning"
        for i = 1, 3 do
            c:circle(ncx, nozzle_y, 4 + i * 5 * (0.6 + 0.4 * pulse) * k, {fill = col,
                opa = math.floor((40 - i * 10) * (0.5 + pulse))})
        end
        local label = string.format("%d\u{00B0}", math.floor((ext.temperature or 0) + 0.5))
        c:text(tx + tw + 8, ty + th * 0.3, label, {font = "small", color = k > 0.95 and "danger" or "warning"})
    end
    -- The blade
    if phase == "cutting" then
        local yb = ty + th * 0.72
        local sweep = (math.sin(t * 9) + 1) / 2
        c:line(tx - 14 + sweep * (tw + 28), yb - 6, tx - 14 + sweep * (tw + 28), yb + 6,
            {color = "danger", width = 3})
        c:line(tx - 10, yb, tx + tw + 10, yb, {color = "danger", width = 1, opa = math.floor(40 + 60 * sweep)})
    end
    -- Purge: drops falling into the box
    local box_y = math.floor(h * 0.86)
    outline(c, ncx - tw * 0.8, box_y, tw * 1.6, h - box_y - 2, "border", 2)
    if phase == "pulling" or phase == "checking" or phase == "loading" then
        for k = 0, 3 do
            local f = (t * 1.3 + k / 4) % 1
            c:circle(ncx + math.sin(k * 2.1) * 3, nozzle_y + 4 + f * (box_y - nozzle_y),
                3 + 1.5 * (1 - f), {fill = "primary", opa = math.floor(100 - 50 * f)})
        end
    end

    draw_ring(c, rcx, rcy, R, math.max(4, math.floor(R / 6)))
    c:commit()
end

local function draw_badge()
    local w, h = badge:size()
    if w < 20 or h < 20 then return end
    local r = math.floor(math.min(w, h) / 2 - 8)
    draw_ring(badge, w / 2, h / 2, r, math.max(3, math.floor(r / 6)))
    badge:commit()
end

-------------------------------------------------------------------------------
-- Frames: 30 per second while something moves, otherwise none

local function animating()
    return (overlay and overlay:is_open()) or (cal and cal.state == "running") or celebrate ~= nil
        or shake ~= nil or not (cal and cal.calibrated and cal.calibrated ~= "")
end

local function frame()
    t = t + DT
    local target_prog = cal and cal.progress or 0
    if cal and cal.state == "done" then target_prog = 1 end
    prog = ease(prog, target_prog, 3)
    if celebrate then
        celebrate = celebrate + DT
        if celebrate > 1.6 then celebrate = nil end
    end
    if shake then
        shake = shake + DT
        if shake > 0.7 then shake = nil end
    end
    if overlay and overlay:is_open() then draw_scene() end
    draw_badge()
    if not animating() and frame_timer then
        frame_timer:cancel()
        frame_timer = nil
    end
end

local function wake()
    if not frame_timer then
        frame_timer = helix.timer.every(FRAME_MS, frame)
    end
end

scene:on_size(function() tube.w = 0; draw_scene() end)
badge:on_size(function() draw_badge() end)

-------------------------------------------------------------------------------
-- Status

local function open()
    overlay = helix.ui.overlay("ifs-calibrate__wizard", {
        on_open = function() wake() end,
        on_close = function() overlay = nil end,
    })
end

local function on_status(status, snapshot)
    if snapshot then
        cal = status.ifs_calibrate
        mmu = status.mmu or {}
        vars = (status.save_variables or {}).variables or {}
        ext = status.extruder or {}
    else
        if status.ifs_calibrate then
            cal = cal or {}
            for k, v in pairs(status.ifs_calibrate) do cal[k] = v end
        end
        if status.mmu then for k, v in pairs(status.mmu) do mmu[k] = v end end
        if status.save_variables and status.save_variables.variables then
            vars = status.save_variables.variables
        end
        if status.extruder then for k, v in pairs(status.extruder) do ext[k] = v end end
    end
    local st = cal and cal.state
    if st ~= last_state then
        if st == "done" and last_state == "running" then
            celebrate = 0
            helix.sound.play("print_complete", "event")
        elseif (st == "failed" or st == "aborted") and last_state == "running" then
            shake = 0
            helix.sound.play("error_alert", "event")
        elseif st == "running" and last_state ~= nil then
            prog = 0
            if helix.settings.get("auto_open") and not (overlay and overlay:is_open()) then
                open()
            end
        end
        last_state = st
    end
    if status.ifs_calibrate == nil or (status.ifs_calibrate and status.ifs_calibrate.results)
            or status.save_variables then
        update_table()
    end
    update_words()
    -- The reminder on the screen, once per session (Klipper also prompts)
    if cal and not warned and (cal.calibrated or "") == "" and st ~= "running"
            and helix.printer.get("klippy_state") == "ready" then
        local ps = helix.printer.get("print_state")
        if ps ~= "printing" and ps ~= "paused" then
            warned = true
            helix.ui.toast("The IFS isn't calibrated for Happy Hare yet: open IFS Calibration", "warning")
        end
    end
    wake()
end

-- A development copy may carry demo.lua, which plays a scripted run instead
-- of following the printer (the plugin as shipped has none)
local has_demo, demo = pcall(require, "demo")
if has_demo and type(demo) == "table" then
    demo.start(on_status)
else
    helix.moonraker.subscribe({
        ifs_calibrate = true,
        mmu = {"gate_status", "gate", "filament_pos", "gate_material", "gate_temperature"},
        extruder = {"temperature", "target"},
        save_variables = {"variables"},
    }, on_status)
end

-------------------------------------------------------------------------------
-- Buttons and menus

local function run(cmd)
    local ok, err = helix.gcode(cmd)
    if not ok then
        helix.ui.toast(err or ("Couldn't send " .. cmd), "error")
    end
    return ok
end

helix.ui.on("open", function() open() end)

-------------------------------------------------------------------------------
-- Materials: the calibration heats the nozzle to the slot's material
-- temperature and refuses a slot without one, so the screen asks first

-- The same table as MATERIAL_TEMPS in extras/ifs_calibrate.py
local MATERIAL_TEMPS = {PLA = 220, ["PLA-CF"] = 220, SILK = 220, PETG = 240,
                        ["PETG-CF"] = 240, ABS = 250, ASA = 250, TPU = 230}

local mat_dialog = nil   -- the open "Which filament?" dialog
local mat_queue = nil    -- slots still to ask about, the first being asked
local mat_then = nil     -- what runs once every slot has a material
local mat_next = nil     -- after the dialog closes: "ask", "other" or nil

local function slot_material(s)
    local m = mmu.gate_material and mmu.gate_material[s + 1]
    if type(m) == "string" and m:match("%S") then return m end
    return nil
end

local function slot_temp(s)
    local m = slot_material(s)
    if not m then return nil end
    local t = MATERIAL_TEMPS[m:upper():gsub("^%s+", ""):gsub("%s+$", "")]
    if t then return t end
    t = mmu.gate_temperature and mmu.gate_temperature[s + 1]
    if type(t) == "number" and t >= 170 then return math.floor(t) end
    return nil
end

local function slots_with_filament()
    local out = {}
    for i, v in ipairs(mmu.gate_status or {}) do
        if v and v ~= 0 then out[#out + 1] = i - 1 end
    end
    return out
end

local function forget_materials()
    mat_queue, mat_then, mat_next = nil, nil, nil
end

local ask_next

local function mat_closed(how)
    mat_dialog = nil
    local nxt = mat_next
    mat_next = nil
    if nxt == "ask" then
        ask_next()
    elseif nxt == "other" then
        local s = mat_queue and mat_queue[1]
        if s == nil then return end
        helix.ui.edit_text({
            title = string.format("Slot %d material", s + 1), value = "", max_length = 16,
            placeholder = "PC, PA, HIPS...",
            validate = function(v)
                if not v:match("^[%w%-_ ]+$") or not v:match("%w") then
                    return false, "Letters, digits and - only"
                end
                return true
            end,
            on_accept = function(name)
                name = name:gsub("^%s+", ""):gsub("%s+$", ""):gsub("%s+", "-"):upper()
                helix.ui.edit_number({
                    title = name .. " nozzle temperature", value = 230, min = 170, max = 320,
                    decimals = 0, unit = "C", default = 230,
                    on_accept = function(temp)
                        if run(string.format("MMU_GATE_MAP GATE=%d MATERIAL=%s TEMP=%d QUIET=1", s, name, temp)) then
                            mmu.gate_material = mmu.gate_material or {}
                            mmu.gate_temperature = mmu.gate_temperature or {}
                            mmu.gate_material[s + 1] = name
                            mmu.gate_temperature[s + 1] = temp
                            table.remove(mat_queue, 1)
                            ask_next()
                        else
                            forget_materials()
                        end
                    end,
                    on_cancel = forget_materials,
                })
            end,
            on_cancel = forget_materials,
        })
    elseif how == "user" then
        forget_materials()
    end
end

ask_next = function()
    if not mat_queue then return end
    while mat_queue[1] ~= nil and slot_material(mat_queue[1]) do table.remove(mat_queue, 1) end
    if mat_queue[1] == nil then
        local f = mat_then
        forget_materials()
        -- After the dialog's fade, so the next dialog's backdrop doesn't catch it
        if f then helix.timer.after(250, f) end
        return
    end
    local s = mat_queue[1]
    mat_text:set(string.format("Slot %d has filament but no material set. Which is it? "
        .. "The nozzle heats to that material's temperature.", s + 1))
    mat_temps_text:set("PLA, Silk, PLA-CF 220 C; PETG, PETG-CF 240 C; ABS, ASA 250 C; TPU 230 C")
    mat_dialog = helix.ui.dialog("ifs-calibrate__material", {on_close = mat_closed})
end

-- Runs fn once every slot in slots has a material, asking for the missing ones
local function with_materials(slots, fn)
    if mat_queue then return end   -- already asking
    mat_queue = {}
    for _, s in ipairs(slots) do
        if not slot_material(s) then mat_queue[#mat_queue + 1] = s end
    end
    mat_then = fn
    ask_next()
end

helix.ui.on("pick", function(material)
    local s = mat_queue and mat_queue[1]
    if s == nil or not material then return end
    if run(string.format("MMU_GATE_MAP GATE=%d MATERIAL=%s QUIET=1", s, material)) then
        -- Until the status update arrives
        mmu.gate_material = mmu.gate_material or {}
        mmu.gate_material[s + 1] = material
        table.remove(mat_queue, 1)
        mat_next = "ask"
    else
        forget_materials()
    end
    if mat_dialog then mat_dialog:close() end
end)

helix.ui.on("pick_other", function()
    mat_next = "other"
    if mat_dialog then mat_dialog:close() end
end)

helix.ui.on("pick_cancel", function()
    forget_materials()
    if mat_dialog then mat_dialog:close() end
end)

local function slot_list(slots)
    local parts = {}
    for _, s in ipairs(slots) do
        parts[#parts + 1] = string.format("slot %d %s %s C", s + 1, slot_material(s) or "?",
                                          tostring(slot_temp(s) or "?"))
    end
    return table.concat(parts, ", ")
end

helix.ui.on("start", function()
    local ps = helix.printer.get("print_state")
    if ps == "printing" or ps == "paused" then
        helix.ui.toast("Not during a print", "warning")
        return
    end
    local slots = slots_with_filament()
    if #slots == 0 then
        helix.ui.toast("No slot has filament: put filament in the slots first", "warning")
        return
    end
    with_materials(slots, function()
        helix.ui.confirm("Calibrate the IFS",
            "The nozzle heats to each slot's material: " .. slot_list(slots) .. ". "
            .. "Each slot is loaded and purges about 210 mm into the box. Stay near the printer.", {
                confirm_text = "Start",
                on_confirm = function()
                    if run("IFS_CALIBRATE") then helix.sound.play("nav_forward") end
                end,
            })
    end)
end)

helix.ui.on("info", function()
    if info then return end
    update_info()
    info = helix.ui.dialog("ifs-calibrate__info", {on_close = function() info = nil end})
end)

helix.ui.on("info_ok", function()
    if info then info:close() end
end)

helix.ui.on("abort", function()
    run("IFS_CALIBRATE ACTION=abort")
end)

helix.ui.on("calibrate_slot", function(ctx)
    local slot = ctx.slot
    with_materials({slot}, function()
        if run("IFS_CALIBRATE SLOTS=" .. tostring(slot)) then
            if not (overlay and overlay:is_open()) then open() end
        end
    end)
end)

helix.ui.on("can_calibrate_slot", function(ctx)
    if not cal then return false end
    if cal.state == "running" then
        return {visible = true, enabled = false, reason = "A calibration is running"}
    end
    local gs = mmu.gate_status
    if (ctx.unit or 0) ~= 0 or not gs or not gs[(ctx.slot or 0) + 1] or gs[ctx.slot + 1] == 0 then
        return {visible = true, enabled = false, reason = "No filament in this slot"}
    end
    return true
end)

update_words()
wake()
