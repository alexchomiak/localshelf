-- Local library actions only. Never purge a KOReader sidecar or call Calibre.
local UI=require("ui/uimanager")
local Info=require("ui/widget/infomessage")
local BookList=require("ui/widget/booklist")
local util=require("ffi/util")
local lfs=require("libs/libkoreader-lfs")
local S=require("shelfsync")
local M={}

local function info(text) UI:show(Info:new{text=text}) end

local function available(view,b)
    if view.closed or view.busy or b.remote or not b.path then return end
    local path=b.path
    local dir,name=path:match("^(.*)/([^/]+)$")
    if (dir~=S.root and dir~=S.existing) or not require("shelfcore").parse(name)
            or util.realpath(path)~=path or lfs.attributes(path,"mode")~="file" then
        info("File unavailable. Reopen Local Shelf.")
        return
    end
    local doc=view.owner.document
    if doc and (doc.file==path or (doc.file and util.realpath(doc.file)==path)) then
        info("Close this book in KOReader first, then open Local Shelf from the file browser.")
        return
    end
    return true
end

local function reset(path)
    if not require("docsettings"):hasSidecarFile(path) then return true end
    local settings=BookList.getDocSettings(path)
    for _,key in ipairs({"last_page","last_xpointer","last_percent"}) do
        settings:delSetting(key)
    end
    settings:saveSetting("percent_finished",0)
    local summary=settings:readSetting("summary",{})
    summary.status="reading"
    summary.modified=os.date("%Y-%m-%d")
    settings:saveSetting("summary",summary)
    return settings:flush()
end

local function offload(path)
    local id=path:match("/([%x%-]+)%.%w+$")
    local meta=path..".json"
    local marker
    if path:match("^(.*)/")==S.root and lfs.attributes(meta) then
        if not id or #id~=36 or lfs.attributes(meta,"mode")~="file" then return false end
        marker=S.root.."/"..id..".offloaded"
        if lfs.attributes(marker) or not os.rename(meta,marker) then return false end
    end
    if os.remove(path) then return true end
    if marker then os.rename(marker,meta) end
    return false
end

function M.show(view,b)
    if not available(view,b) then return end
    local dialog
    local function confirm(remove)
        UI:close(dialog)
        local label=remove and "Offload" or "Clear progress"
        local message=remove and "Delete the book file from this Kindle? Calibre and KOReader annotations stay in place. Make sure you have another copy."
            or "Return to the beginning and mark unread in Local Shelf? Bookmarks, highlights, notes and reading statistics stay in place."
        UI:show(require("ui/widget/confirmbox"):new{
            text=b.title.."\n"..b.path:match("[^/]+$").."\n\n"..message,
            ok_text=label,
            ok_callback=function()
                if not available(view,b) then return end
                if remove then pcall(require("shelfcache").forget,b) end
                local ok,saved=pcall(remove and offload or reset,b.path)
                if not ok or not saved then
                    return info(remove and "Could not offload this book." or "Could not save reading progress.")
                end
                BookList.resetBookInfoCache(b.path)
                if remove then
                    view.account.reloadLocal(view)
                else
                    b.state=nil
                    view:selectBooks()
                    view:refresh()
                end
            end,
        })
    end
    dialog=require("ui/widget/buttondialog"):new{
        title=b.title,
        buttons={
            {{text="Clear progress",callback=function() confirm(false) end}},
            {{text="Offload",callback=function() confirm(true) end}},
            {{text="Cancel",callback=function() UI:close(dialog) end}},
        },
    }
    UI:show(dialog)
end
return M
