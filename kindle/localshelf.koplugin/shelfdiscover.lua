-- Dedicated Discover key. Never send OPDS credentials to the connector.
local UI=require("ui/uimanager")
local Info=require("ui/widget/infomessage")
local Input=require("ui/widget/inputdialog")
local Menu=require("ui/widget/menu")
local Confirm=require("ui/widget/confirmbox")
local json=require("rapidjson")
local D={}
local Login=require("shelflogin")
local token
local watched={}
local function disconnect(view)
    token=nil
    watched={}
    view.watching=nil
end
local setting="localshelf_discover_host"
local function validHost(s)
    if type(s)~="string" or #s>253 or not s:match("^[A-Za-z0-9.-]+$")
        or not s:find(".",1,true) or s:find("..",1,true)
        or s:sub(1,1)=="." or s:sub(-1)=="." then return false end
    for label in s:gmatch("[^.]+") do
        if #label>63 or label:sub(1,1)=="-" or label:sub(-1)=="-" then return false end
    end
    return true
end
local host=G_reader_settings and G_reader_settings:readSetting(setting)
if not validHost(host) then host=require("shelfconfig").discover end
local function info(text) UI:show(Info:new{text=text}) end
local function menu(title,items)
    local m=Menu:new{title=title,item_table=items,width=require("device").screen:getWidth(),is_popout=false}
    m.close_callback=function() UI:close(m) end
    UI:show(m)
    return m
end
local function prompt(title,masked,nextfn,changeHost,initial)
    local dlg,remember
    local function submit()
        local s=dlg:getInputText()
        local save=remember and remember.checked
        UI:close(dlg)
        UI:nextTick(function() nextfn(s,save) end)
    end
    local buttons={{{text="Cancel",callback=function() UI:close(dlg) end},
        {text=masked and "Connect" or initial and "Save" or "Search",is_enter_default=true,callback=submit}}}
    if changeHost then
        buttons[2]={{text="Change server",callback=function()
            UI:close(dlg)
            UI:nextTick(changeHost)
        end}}
    end
    dlg=Input:new{title=title,input=initial or "",text_type=masked and "password" or nil,buttons=buttons}
    if masked then
        remember=require("ui/widget/checkbutton"):new{
            text="Remember me on this Kindle",checked=false,parent=dlg}
        dlg:addWidget(remember)
    end
    UI:show(dlg)
    dlg:onShowKeyboard()
end
local function post(view,route,args,done,background,failed,candidate)
    local current,server=token,host
    local key=candidate or current
    if not key then return info("Connect to LocalShelf first.") end
    view.account.work(view,route=="search" and "Searching…" or route=="request" and "Requesting book…" or "Checking requests…",function(dir)
        local base="https://"..server.."/discover/api/"
        local file=dir.."/feed"
        -- Encode payload and send authorization via stdin, never as command arguments.
        local body=json.encode(args)
        local cmd="/usr/bin/curl -q -gs --proto '=https' --cacert /mnt/us/koreader/data/ca-bundle.crt"
            .." --connect-timeout 10 --max-time 90 --max-filesize 1048576 --config -"
            .." -H 'Content-Type: application/json' -o "..file.." -w '%{http_code}' -- "..base..route
            .." >"..dir.."/status && echo ok >>"..dir.."/status"
        local p=assert(io.popen(cmd,"w"))
        p:write('header = "Authorization: Bearer '..key..'"\n')
        p:write('data = "'..body:gsub('\\','\\\\'):gsub('"','\\"')..'"\n')
        p:close()
        local f=assert(io.open(dir.."/status","rb"))
        local status=f:read("*a")
        f:close()
        if status:match("^401") then return {error="LocalShelf key rejected.",reset=true} end
        if not status:match("^200ok") and not status:match("^400ok") then error("network",0) end
        local r=assert(io.open(file,"rb"))
        local data=r:read(1048576)
        r:close()
        return json.decode(data)
    end,function(r)
        if current~=token or server~=host then return end
        if r.reset and not candidate then
            disconnect(view)
            if not Login.discover(host).forget() then
                return info("Key rejected. Could not remove the stored key.")
            end
        end
        if r.error then
            if failed then failed() end
            if r.reset or not failed then info(r.error) end
            return
        end
        done(r)
    end,background,failed)
end
local function watch(view,id)
    if not id then return end
    watched[id]=true
    if view.watching then return end
    local session=token
    local function tick()
        view.watching=nil
        if not session or token~=session or view.closed or not next(watched) then return end
        local function later()
            view.watching=true
            UI:scheduleIn(12,tick)
        end
        if view.account.busy() then return later() end
        view.watching=true
        local ids={}
        for uid in pairs(watched) do
            ids[#ids+1]=uid
            if #ids==50 then break end
        end
        post(view,"requests",{ids=ids},function(result)
            view.watching=nil
            if session~=token or view.closed then return end
            local refresh=false
            for _,job in ipairs(result.items or {}) do
                if watched[job.id] then
                    if job.status=="imported" or job.status=="duplicate" then
                        watched[job.id]=nil
                        refresh=true
                    elseif job.status=="review" then
                        watched[job.id]=nil
                        info(job.title.." needs review. See My requests.")
                    end
                end
            end
            if refresh then
                local function sync()
                    if view.closed or token~=session then return end
                    if view.account.busy() then UI:scheduleIn(2,sync) else view.account.refresh(view) end
                end
                sync()
            end
            if next(watched) then later() end
        end,true,later)
    end
    view.watching=true
    UI:scheduleIn(4,tick)
end
function D.resume(view)
    if token and next(watched) then watch(view,next(watched)) end
end
local formats={epub=true,pdf=true,azw=true,azw3=true,mobi=true,cbz=true,cbr=true,djvu=true,fb2=true,txt=true}
local function fileRow(b)
    local filename=b.filename and b.filename~=""
    local name=filename and b.filename or b.title
    local kind=(b.format or ""):lower():gsub("^%.","")
    if not formats[kind] then
        kind=name:lower():match("%.([%w]+)$")
        if not formats[kind] then
            kind=nil
            for word in (name.." "..b.title):lower():gmatch("%w+") do
                if formats[word] then kind=word break end
            end
        end
    end
    local size=tonumber(b.size) or 0
    local sizeText=size<=0 and "Size unknown" or size<1048576 and
        string.format("%d KiB",math.ceil(size/1024)) or string.format("%.1f MiB",size/1048576)
    local direct=b.source=="Z-Library"
    local detail=direct and b.author or b.indexer
    if not detail or detail=="" then detail=b.title~=name and b.title or "" end
    return {id=b.id,name=name,filename=filename,kind=kind and kind:upper() or "Unknown",
        sizeText=sizeText,detail=detail,source=b.source or "Prowlarr",
        seeds=direct and "" or (b.seeders or 0).." seeds"}
end

local function waitForBook(view,grid,res,title,finish,torrent)
    watched[res.id]=nil
    grid.waiting,grid.torrent=title,torrent
    local function display(job)
        local status=job.status
        local step=(status=="imported" or status=="duplicate") and 4
            or status=="importing" and 3 or status=="downloading" and 2 or 1
        local percent
        if torrent and step==2 and tonumber(job.progress) then
            percent=math.max(0,math.min(100,math.floor(tonumber(job.progress))))
        end
        if grid.transferStatus~=status or grid.percent~=percent then
            grid.step,grid.transferStatus,grid.percent=step,status,percent
            grid:refresh()
        end
    end
    local function stop(message)
        if grid.closed then return end
        finish()
        info(message)
    end
    local failures=0
    local function tick()
        if view.closed or grid.closed then return end
        post(grid,"requests",{ids={res.id},foreground=torrent},function(result)
            if grid.closed or view.closed then return end
            local job=result.items and result.items[1]
            if not job or job.id~=res.id then return stop("Request unavailable. Check My Requests.") end
            failures=0
            if job.status=="review" then
                return stop(job.note~="" and job.note or "Import needs review. See My Requests.")
            end
            display(job)
            if grid.step==4 then
                view.account.syncImported(view,grid,job,finish,stop)
            else
                UI:scheduleIn(torrent and 5 or 3,tick)
            end
        end,true,function()
            if grid.closed then return end
            failures=failures+1
            if failures<3 and token then UI:scheduleIn(torrent and 5 or 4,tick)
            else stop("Could not check the download. See My Requests.") end
        end)
    end
    grid.background=function()
        if grid.closed then return end
        finish()
        watch(view,res.id)
    end
    display(res)
    UI:scheduleIn(0.4,tick)
end
local function requests(view)
    post(view,"requests",{limit=50},function(r)
        local rows={}
        for _,b in ipairs(r.items) do
            local state=b.status=="downloading" and b.direct~=1 and tostring(b.progress).."%" or b.status
            rows[#rows+1]={text=state.."  ·  "..(b.local_file==1 and "[File] " or b.direct==1 and "[Z-Library] " or "[Prowlarr] ")..b.title,callback=function()
                if b.status=="imported" or b.status=="duplicate" then
                    view.account.refresh(view)
                elseif b.local_file~=1 and (b.status=="queued" or b.status=="submitting"
                        or b.status=="downloading" or b.status=="importing") then
                    local grid=require("shelfresults"):new{account=view.account,books={},match={title=b.title}}
                    UI:show(grid,"ui")
                    waitForBook(view,grid,b,b.title,function()
                        UI:close(grid)
                        view:refresh()
                    end,b.direct~=1)
                else info(b.title.."\n"..state.."\n"..b.note) end
            end}
        end
        if #rows==0 then return info("No requests yet.") end
        menu("Requests · tap to track or refresh",rows)
    end)
end
local function options(view,book,parent,original)
    local grid
    local function finish()
        UI:close(grid)
        if parent then UI:close(parent) end
        if original then UI:close(original) end
        view:refresh()
    end
    local function choose(row)
        local description=(row.filename and "File: " or "Release: ")..row.name
        if row.detail~="" then description=description.."\n"..row.detail end
        local summary=row.source.." · "..row.kind.." · "..row.sizeText
        if row.seeds~="" then summary=summary.." · "..row.seeds end
        local function submit(retry)
            post(grid,"request",{id=row.id,retry_id=retry},function(res)
                if res.retry_available and res.id then
                    UI:show(Confirm:new{
                        text=(res.note or "Previous transfer unconfirmed.").."\n\nCheck qBittorrent and submit again only if the tag is missing?",
                        ok_text="Retry missing transfer",ok_callback=function() submit(res.id) end})
                    return
                end
                if res.status=="review" then
                    return info(res.note and res.note~="" and res.note or "See My Requests for details.")
                end
                if not res.id then return info("Request ID missing. Check My Requests.") end
                waitForBook(view,grid,res,row.name,finish,row.source~="Z-Library")
            end)
        end
        UI:show(Confirm:new{text=description.."\n"..summary.."\n\nDownload and import into Calibre?",
            ok_text="Request",ok_callback=function() submit() end})
    end
    grid=require("shelfresults"):new{account=view.account,books={},match=book,choose=choose,moreResults=true,
        source=original and original.source or "Both"}
    if not parent then
        grid.browse=function()
            post(grid,"search",{query=book.query,mode="books"},function(r)
                local rows={}
                for _,item in ipairs(r.items) do
                    if item.title~="Search exact words" then
                        rows[#rows+1]={title=item.title,author=item.author,year=item.year,query=item.query,
                            remote=true,uuid="result"..(#rows+1),cover_id=item.cover_id}
                    end
                end
                if #rows==0 then return info("No Open Library matches. Showing file results.") end
                local titles
                titles=require("shelfresults"):new{books=rows,term=book.query,account=view.account,
                    exact=function() UI:close(titles) end,
                    choose=function(item) options(view,item,titles,grid) end}
                UI:show(titles,"ui")
            end)
        end
    end
    UI:show(grid,"ui")
    local function failed()
        if not grid.closed and not grid.waiting then grid:update(false,"Search interrupted. Try again.") end
    end
    local function receive(r)
        if grid.closed or grid.waiting or view.closed then return end
        for _,b in ipairs(r.items) do
            grid.books[#grid.books+1]=fileRow(b)
        end
        local warning=r.failed and #r.failed>0 and "Unavailable: "..table.concat(r.failed,", ") or nil
        if #r.items>0 or not r.more or warning~=grid.warning then grid:update(r.more,warning) end
        if r.more then
            UI:scheduleIn(0.05,function()
                if not grid.closed and not grid.waiting and not view.closed then
                    post(grid,"search",{mode="options",cursor=r.cursor},receive,true,failed)
                end
            end)
        end
    end
    post(grid,"search",{mode="options",query=book.query},receive,true,failed)
end
local function search(view)
    prompt("Add Book · title or author",false,function(q)
        if #q<2 or #q>160 then return info("Enter 2–160 characters.") end
        options(view,{title=q,query=q})
    end)
end
local function changeServer(view,after)
    prompt("LocalShelf hostname (HTTPS)",false,function(s)
        if not validHost(s) or s:lower()=="discover.example.org" then
            return info("Enter a DNS hostname without a scheme, port or path.")
        end
        if s:lower()~=host then
            if not Login.discover(host).forget() then
                return info("Could not forget the saved key. Server unchanged.")
            end
            disconnect(view)
        end
        host=s:lower()
        G_reader_settings:saveSetting(setting,host)
        D.open(view,after)
    end,nil,host=="discover.example.org" and "" or host)
end
function D.open(view,after)
    after=after or search
    if host=="discover.example.org" or not validHost(host) then return changeServer(view,after) end
    local storage=Login.discover(host)
    if not token then token=storage.read() end
    if token then return after(view) end
    prompt("Kindle API key\n"..host,true,function(s,remember)
        if #s<24 or #s>128 or not s:match("^[%w_-]+$") then return info("Enter your Kindle API key from Connections.") end
        post(view,"requests",{limit=1},function(result)
            if type(result.items)~="table" then return info("Unexpected LocalShelf response.") end
            token=s
            local saved=remember and storage.save(s)
            after(view)
            if remember and not saved then
                info("Private storage unavailable. Connected for this session only.")
            end
        end,false,nil,s)
    end,function() changeServer(view,after) end)
end
function D.settings(view)
    return {
        {text="My Requests",callback=function() D.open(view,requests) end},
        {text="Change Server · "..host,callback=function()
            changeServer(view,function() info("Connected to "..host) end)
        end},
        {text="Sign out and forget key",callback=function()
            disconnect(view)
            if not Login.discover(host).forget() then
                return info("Signed out, but the saved key could not be removed.")
            end
            info("Signed out of LocalShelf. Key forgotten on this Kindle.")
        end},
    }
end
return D
