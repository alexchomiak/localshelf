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
local function menu(title,items,finish)
    local m=Menu:new{title=title,item_table=items,width=require("device").screen:getWidth(),is_popout=false}
    m.close_callback=function() if finish then finish() end UI:close(m) end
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
    if not key then return info("Connect to Discover first.") end
    view.account.work(view,route=="search" and "Searching…" or "Checking requests…",function(dir)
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
        if status:match("^401") then return {error="Discover token rejected.",reset=true} end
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
        if r.error then if failed and not r.reset then return failed() end return info(r.error) end
        done(r)
    end,background,failed)
end
local function requests(view)
    post(view,"requests",{limit=50},function(r)
        local rows={}
        for _,b in ipairs(r.items) do
            local state=b.status=="downloading" and b.direct~=1 and tostring(b.progress).."%" or b.status
            rows[#rows+1]={text=state.."  ·  "..(b.local_file==1 and "[File] " or b.direct==1 and "[Z-Library] " or "[Prowlarr] ")..b.title,callback=function()
                if b.status=="imported" or b.status=="duplicate" then
                    view.account.refresh(view)
                else info(b.title.."\n"..state.."\n"..b.note) end
            end}
        end
        if #rows==0 then return info("No requests yet.") end
        menu("Requests · tap imported to refresh All",rows)
    end)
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
local function options(view,book)
    local rows,m={},nil
    local closed=false
    local function receive(r)
        if closed or view.closed then return end
        for _,b in ipairs(r.items) do
            local direct=b.source=="Z-Library"
            local name=b.filename and b.filename~="" and b.filename or b.title
            local label="["..b.source.."] "
            local size=b.size>0 and string.format("%.1f MiB",b.size/1048576) or "Size unknown"
            local details=direct and string.upper(b.format) or b.seeders.." seeds"
            if b.indexer and b.indexer~="" then details=details.." · "..b.indexer end
            local summary=label..details.." · "..size
            rows[#rows+1]={text=summary.." · "..name,callback=function()
                local description=b.filename and b.filename~="" and "File: "..name or "Release: "..name
                if b.author and b.author~="" then description=description.."\n"..b.author end
                UI:show(Confirm:new{text=description.."\n"..summary.."\n\nDownload and import into Calibre?",
                    ok_text="Request",ok_callback=function()
                        post(view,"request",{id=b.id},function(res)
                            if res.status=="imported" or res.status=="duplicate" then
                                view.account.refresh(view)
                            else
                                info("Request status: "..res.status)
                                watch(view,res.id)
                            end
                        end)
                    end})
            end}
        end
        local title=#rows.." options"..(r.more and " · Searching…" or "")
        if r.failed and #r.failed>0 then title=title.." · Unavailable: "..table.concat(r.failed,", ") end
        if #rows==0 and not r.more then return info(title) end
        if not m then
            m=menu(title,#rows>0 and rows or {{text="Looking for files…",select_enabled=false}},
                function() closed=true end)
        elseif #r.items>0 or not r.more then
            local first=((m.page or 1)-1)*(m.perpage or 1)+1
            m:switchItemTable(title,rows,first)
        end
        if r.more then
            UI:scheduleIn(0.05,function()
                if not closed and not view.closed then
                    post(view,"search",{mode="options",cursor=r.cursor},receive,true,function()
                        if not closed then info("Search interrupted. Try again.") end
                    end)
                end
            end)
        end
    end
    post(view,"search",{mode="options",query=book.query},receive)
end
local function search(view)
    prompt("Search books · title or author",false,function(q)
        if #q<2 or #q>160 then return info("Enter 2–160 characters.") end
        post(view,"search",{query=q,mode="books"},function(r)
            local rows={}
            for _,book in ipairs(r.items) do
                rows[#rows+1]={text=book.title.." · "..book.author..(book.year and " · "..book.year or ""),
                    callback=function() options(view,book) end}
            end
            menu("Select a book",rows)
        end)
    end)
end
local function changeServer(view)
    prompt("Discover hostname (HTTPS)",false,function(s)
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
        D.open(view)
    end,nil,host=="discover.example.org" and "" or host)
end
function D.open(view)
    if host=="discover.example.org" or not validHost(host) then return changeServer(view) end
    local storage=Login.discover(host)
    if not token then token=storage.read() end
    if not token then
        return prompt("Kindle API key\n"..host,true,function(s,remember)
            if #s<24 or #s>128 or not s:match("^[%w_-]+$") then return info("Enter your Kindle API key from Connections.") end
            -- Only persist a key after a successful authenticated, read-only request.
            post(view,"requests",{limit=1},function(result)
                if type(result.items)~="table" then return info("Unexpected Discover response.") end
                token=s
                local saved=remember and storage.save(s)
                D.open(view)
                if remember and not saved then
                    info("Private storage unavailable. Connected for this session only.")
                end
            end,false,nil,s)
        end,function() changeServer(view) end)
    end
    menu("Discover",{
        {text="Search books",callback=function() search(view) end},
        {text="My requests",callback=function() requests(view) end},
        {text="Change server · "..host,callback=function() changeServer(view) end},
        {text="Sign out and forget key",callback=function()
            disconnect(view)
            if not storage.forget() then
                return info("Signed out, but the saved key could not be removed.")
            end
            info("Signed out of Discover. Key forgotten on this Kindle.")
        end},
    })
end
return D
