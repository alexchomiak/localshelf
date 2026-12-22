local UI=require("ui/uimanager")
local Menu=require("ui/widget/menu")
local Info=require("ui/widget/infomessage")
local Device=require("device")
local util=require("ffi/util")
local Network=require("ui/network/manager")
local C=require("shelfcore")
local S=require("shelfsync")
local P=require("ui/widget/container/widgetcontainer"):extend{name="localshelf",is_doc_only=false}
local result="/mnt/us/koreader/plugins/localshelf.koplugin/.result"
local enabled="/mnt/us/koreader/plugins/localshelf.koplugin/.auto"
local lfs=require("libs/libkoreader-lfs")
local pid,active,scheduled,started
local startup="localshelf_startup"
local restart="localshelf_restart_time"
local A=require("shelfaccount")
local function info(t) UI:show(Info:new{text=t}) end
local function stop()
    A.cancel()
    if scheduled then UI:unschedule(scheduled) scheduled=nil end
    if pid then util.terminateSubProcess(pid) pid=nil end
end
local function run(test)
    if A.busy() then return end
    if pid then return info("Shelf sync is running") end
    if not test and not lfs.attributes("/mnt/us/koreader/settings/localshelf.netrc") then
        return info("No dedicated server login configured. No downloads started.")
    end
    if not Network:isWifiOn() or not Network:isConnected() then
        if test then info("Connect Wi-Fi to check the catalog.") end
        return
    end
    if test and Network:hasDefaultRoute()==false then
        return info("Wi-Fi has an address but the Kindle has no default route. Public servers may be unreachable. No login attempted.")
    end
    if not test and not (Device.powerd:isCharging() or Device.powerd:isCharged()) then return end
    os.remove(result)
    pid=util.runInSubProcess(function()
        local ok,msg,done=pcall(test and S.probe or S.batch)
        if not ok and msg~="Login required. Sync stopped." then msg="Sync paused. Check connection, storage and catalog format." end
        S.save(result,{ok=ok,msg=msg or "Catalog reachable. No books downloaded.",done=done or false})
    end)
    if not pid then return info("Could not start shelf worker") end
    local current=pid
    local function poll()
        if pid~=current then return end
        if not util.isSubProcessDone(current) then return UI:scheduleIn(1,poll) end
        pid=nil
        local ok,r=pcall(S.load,result)
        if not ok or not r then return info("Shelf worker stopped") end
        if test or not r.ok then info(r.msg) end
        if not test and r.ok and active then
            scheduled=function() if active then run(false) end end
            UI:scheduleIn(r.done and 21600 or 5,scheduled)
        end
    end
    UI:scheduleIn(1,poll)
end
function P:init()
    self.ui.menu:registerToMainMenu(self)
    active=lfs.attributes(enabled)~=nil
    self:onNetworkConnected()
    -- KOReader creates a new plugin instance on every reader/file manager switch.
    if started then return end
    started=true
    local stamp=G_reader_settings:readSetting(restart)
    if stamp then G_reader_settings:delSetting(restart) end
    local age=type(stamp)=="number" and os.time()-stamp
    local restarted=age and age>=0 and age<300
    local normal=not self.ui.view and G_reader_settings:readSetting("start_with","filemanager")=="filemanager"
    if G_reader_settings:readSetting(startup)~=false and (normal or restarted) then
        UI:nextTick(function()
            if UI:isWidgetShown(self.ui) then self:shelf(restarted) end
        end)
    end
end
function P:onRestart()
    G_reader_settings:saveSetting(restart,os.time())
end
function P:restart(view)
    local Confirm=require("ui/widget/confirmbox")
    UI:show(Confirm:new{text="Restart KOReader now?",ok_text="Restart",ok_callback=function()
        if view.closed then return end
        stop()
        UI:close(view)
        self:onRestart()
        UI:broadcastEvent(require("ui/event"):new("Restart"))
    end})
end
function P:onNetworkConnected()
    if active and not pid and not A.busy() then
        stop()
        scheduled=function() if active then run(false) end end
        UI:scheduleIn(20,scheduled)
    end
end
P.onResume=P.onNetworkConnected
P.onCharging=P.onNetworkConnected
P.onSuspend=stop
P.onNetworkDisconnected=stop
P.onCloseWidget=stop
local function show(title,items)
    local menu=Menu:new{title=title,item_table=items,width=Device.screen:getWidth(),is_popout=false}
    menu.close_callback=function() UI:close(menu) end
    UI:show(menu)
end
function P:shelf(restarted)
    if self.opening then return end
    self.opening=true
    local loading=Info:new{text="Loading library…",dismissable=false}
    UI:show(loading,"ui")
    -- Let KOReader draw the message before scanning the filesystem.
    UI:tickAfterNext(function()
        local ok,view=pcall(function()
            return A.view(self.ui,function(v) self:more(v) end)
        end)
        self.opening=nil
        UI:close(loading)
        if ok then
            UI:show(view,"ui")
            if restarted then
                local dialog
                dialog=require("ui/widget/buttondialog"):new{title="KOReader Restarted",modal=true,
                    buttons={{{text="Dismiss",callback=function() UI:close(dialog) end}}}}
                UI:show(dialog)
            end
        else
            info("Library could not open. Use the File Browser.")
        end
    end)
end
function P:more(view)
    local ok,r=pcall(S.load,result)
    local choices={
        {text=(A.signed() or A.saved()) and "Refresh OPDS catalog" or "Sign in to OPDS",callback=function() A.refresh(view) end},
        {text=(A.signed() or A.saved()) and "Sign out and forget login" or "About catalog login",callback=function()
            if A.signed() or A.saved() then A.logout(view) else info("Choose Remember me when signing in to save this login on the Kindle. Automatic downloads are separate.") end
        end},
        {text="Check server (no login)",callback=function() run(true) end},
        {text=active and "Pause automatic downloads" or "Enable automatic downloads",callback=function()
            if active then
                stop()
                os.remove(enabled)
                active=lfs.attributes(enabled)~=nil
                info(active and "Could not save pause" or "Automatic downloads paused")
            elseif not lfs.attributes("/mnt/us/koreader/settings/localshelf.netrc") then
                info("Login setup required. Downloads are off.")
            else
                local Confirm=require("ui/widget/confirmbox")
                UI:show(Confirm:new{text="Download all supported books from the default Calibre library while charging on Wi-Fi? Existing files will be kept.",ok_callback=function()
                    S.save(enabled,{enabled=true})
                    active=true
                    run(false)
                end})
            end
        end},
        {text="Sync status",callback=function() info(pid and "Running" or ok and r and r.msg or "No sync yet") end}
    }
    if A.signed() and not A.saved() then
        table.insert(choices,2,{text="Remember login on this Kindle",callback=function() A.remember() end})
    end
    if A.saved() then
        table.insert(choices,2,{text="Change OPDS login",callback=function() A.login(view) end})
    end
    local sections={{text="LocalShelf",bold=true,select_enabled=false}}
    if Device:canRestart() then
        sections[#sections+1]={text="Restart KOReader",callback=function() self:restart(view) end}
    end
    local auto=G_reader_settings:readSetting(startup)~=false
    sections[#sections+1]={text="Open Local Shelf on startup · "..(auto and "On" or "Off"),callback=function()
        G_reader_settings:saveSetting(startup,not auto)
        info(auto and "Local Shelf startup disabled." or "Local Shelf will open on startup.")
    end}
    local cache=require("shelfcache")
    local enabled=cache.enabled()
    sections[#sections+1]={text="Cache covers for All · "..(enabled and "On" or "Off"),callback=function()
        cache.setEnabled(not enabled)
        view:release()
        view:selectBooks()
        view:refresh()
        info(enabled and "Remote cover cache disabled." or "Covers in All will be cached as you browse.")
    end}
    for _,item in ipairs(require("shelfdiscover").settings(view)) do
        sections[#sections+1]=item
    end
    sections[#sections+1]={text="Calibre & sync",bold=true,select_enabled=false}
    for _,item in ipairs(choices) do sections[#sections+1]=item end
    show("Library settings",sections)
end
function P:addToMainMenu(items)
    for _,prefix in ipairs({"filemanager","reader"}) do
        local order=require("ui/elements/"..prefix.."_menu_order")
        -- MenuSorter discards top-level buttons without a submenu definition.
        order.localshelf={}
        C.tab(order["KOMenu:menu_buttons"])
    end
    items.localshelf={text="Local Shelf",icon="book.opened",remember=false,sorting_hint="search",callback=function()
        if self.ui.view then self.ui.menu:onCloseReaderMenu() else self.ui.menu:onCloseFileManagerMenu() end
        UI:nextTick(function() self:shelf() end)
    end}
end
return P
