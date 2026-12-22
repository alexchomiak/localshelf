-- Dedicated session token. Never send OPDS credentials to the connector.
local UI=require("ui/uimanager")
local Info=require("ui/widget/infomessage")
local Input=require("ui/widget/inputdialog")
local Menu=require("ui/widget/menu")
local Confirm=require("ui/widget/confirmbox")
local json=require("rapidjson")
local D={}
local token
local base="https://"..require("shelfconfig").discover.."/discover/api/"
local function info(text) UI:show(Info:new{text=text}) end
local function menu(title,items)
    local m=Menu:new{title=title,item_table=items,width=require("device").screen:getWidth(),is_popout=false}
    m.close_callback=function() UI:close(m) end
    UI:show(m)
end
local function prompt(title,masked,nextfn)
    local dlg
    local function submit()
        local s=dlg:getInputText()
        UI:close(dlg)
        UI:nextTick(function() nextfn(s) end)
    end
    dlg=Input:new{title=title,text_type=masked and "password" or nil,
        buttons={{{text="Cancel",callback=function() UI:close(dlg) end},
        {text=masked and "Connect" or "Search",is_enter_default=true,callback=submit}}}}
    UI:show(dlg)
    dlg:onShowKeyboard()
end
local function post(view,route,args,done)
    if not token then return info("Connect to Discover first.") end
    view.account.work(view,route=="search" and "Searching…" or "Checking requests…",function(dir)
        local file=dir.."/feed"
        -- Encode payload and send authorization via stdin, never as command arguments.
        local body=json.encode(args)
        local cmd="/usr/bin/curl -q -gs --proto '=https' --cacert /mnt/us/koreader/data/ca-bundle.crt"
            .." --connect-timeout 10 --max-time 90 --max-filesize 1048576 --config -"
            .." -H 'Content-Type: application/json' -o "..file.." -w '%{http_code}' -- "..base..route
            .." >"..dir.."/status && echo ok >>"..dir.."/status"
        local p=assert(io.popen(cmd,"w"))
        p:write('header = "Authorization: Bearer '..token..'"\n')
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
        if r.reset then token=nil end
        if r.error then return info(r.error) end
        done(r)
    end)
end
local function requests(view)
    post(view,"requests",{limit=50},function(r)
        local rows={}
        for _,b in ipairs(r.items) do
            local state=b.status=="downloading" and tostring(b.progress).."%" or b.status
            rows[#rows+1]={text=state.."  ·  "..b.title,callback=function()
                if b.status=="imported" or b.status=="duplicate" then
                    view.account.refresh(view)
                else info(b.title.."\n"..state.."\n"..b.note) end
            end}
        end
        if #rows==0 then return info("No requests yet.") end
        menu("Requests · tap imported to refresh All",rows)
    end)
end
local function search(view)
    prompt("Discover · title or author",false,function(q)
        if #q<2 or #q>160 then return info("Enter 2–160 characters.") end
        post(view,"search",{query=q},function(r)
            local rows={}
            for _,b in ipairs(r.items) do
                local details=string.format("%.1f MiB · %d seeds",b.size/1048576,b.seeders)
                rows[#rows+1]={text=b.title.."  ·  "..details,callback=function()
                    UI:show(Confirm:new{text=b.title.."\n"..details.."\n\nQueue this release for download and Calibre import?",
                        ok_text="Request",ok_callback=function()
                            post(view,"request",{id=b.id},function(res) info("Request status: "..res.status) end)
                        end})
                end}
            end
            if #rows==0 then return info("No eligible releases found.") end
            menu("Discover results",rows)
        end)
    end)
end
function D.open(view)
    if not token then
        return prompt("Discover access token · session only",true,function(s)
            if #s<24 or #s>128 or not s:match("^[%w_-]+$") then return info("Enter the connector token, not a Calibre password.") end
            token=s
            D.open(view)
        end)
    end
    menu("Discover",{
        {text="Search releases",callback=function() search(view) end},
        {text="My requests",callback=function() requests(view) end},
        {text="Disconnect Discover",callback=function() token=nil end},
    })
end
return D
