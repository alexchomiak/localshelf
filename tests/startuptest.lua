local modules=package.loaded
local shown,pending,settings,events={},{},{},0
local ui={}
function ui:show(w) shown[#shown+1]=w end
function ui:close(w) for i,x in ipairs(shown) do if x==w then table.remove(shown,i) break end end end
function ui:isWidgetShown(w) return w==shown[1] end
function ui:nextTick(fn) pending[#pending+1]=fn end
ui.tickAfterNext=ui.nextTick
function ui:broadcastEvent(event) assert(event.name=="Restart") events=events+1 end
local function run() while #pending>0 do table.remove(pending,1)() end end
modules["ui/uimanager"]=ui
local widget={new=function(_,opts)return opts end}
for _,key in ipairs({"menu","infomessage","buttondialog","confirmbox"}) do modules["ui/widget/"..key]=widget end
modules["ui/event"]={new=function(_,name)return {name=name} end}
modules["ui/widget/container/widgetcontainer"]={extend=function(_,p)return p end}
modules.device={canRestart=function()return true end,screen={getWidth=function()return 600 end}}
modules["libs/libkoreader-lfs"]={attributes=function()end}
modules["ffi/util"]={}
modules["ui/network/manager"]={}
modules.shelfsync={load=function()end}
modules.shelfcache={enabled=function()return false end}
modules.shelfdiscover={settings=function()return {} end}
modules.shelfaccount={cancel=function()end,signed=function()end,saved=function()end,view=function()return {shelf=true} end}
G_reader_settings={
    readSetting=function(_,k,default) if settings[k]==nil then return default end return settings[k] end,
    saveSetting=function(_,k,v)settings[k]=v end,delSetting=function(_,k)settings[k]=nil end}
local function boot(reader)
    local plugin=dofile("main.lua")
    plugin.ui={menu={registerToMainMenu=function()end},view=reader}
    shown={plugin.ui}
    plugin:init()
    run()
    return plugin
end
local p=boot()
assert(#shown==2 and shown[2].shelf)
p:init() run()
assert(#shown==2)
p:more(shown[2])
local items=shown[3].item_table
assert(items[2].text=="Restart KOReader" and items[4].text=="Cache covers for All · Off")
ui:close(shown[3])
items[2].callback()
assert(events==0 and shown[3].ok_text=="Restart")
shown[3].ok_callback()
assert(events==1)
p=boot()
assert(shown[2].shelf and shown[3].title=="KOReader Restarted")
shown[3].buttons[1][1].callback()
assert(#shown==2)
boot()
assert(#shown==2)
boot(true)
assert(#shown==1)
items[3].callback()
boot()
assert(#shown==1)
print("Passed native restart, one-shot notice, startup toggle and reader launch")
