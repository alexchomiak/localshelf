-- Full-screen local and OPDS library. Only the current page owns cover buffers.
local UI = require("ui/uimanager")
local Screen = require("device").screen
local Input = require("ui/widget/container/inputcontainer")
local Geom = require("ui/geometry")
local Range = require("ui/gesturerange")
local Text = require("ui/widget/textwidget")
local Font = require("ui/font")
local Image = require("ui/widget/imagewidget")
local BB = require("ffi/blitbuffer")
local BookList = require("ui/widget/booklist")
local Cache = require("shelfcache")
local BookInfo = require("apps/filemanager/filemanagerbookinfo")
local History = require("readhistory")
local floor, min, max = math.floor, math.min, math.max
local black, white, muted, line = BB.COLOR_BLACK, BB.COLOR_WHITE, BB.COLOR_GRAY_4, BB.COLOR_GRAY_B
local View = Input:extend{ covers_fullscreen=true, modal=false, stop_events_propagation=true, dithered=true }
local prefs = { mode="Grid", sort="Recent" }
local filters = {"All books","Unread","Reading","Finished","On hold"}
local status = { new="Unread",reading="Reading",complete="Finished",abandoned="On hold" }

local function progress(b)
    if b.remote then
        b.percent,b.badge=0,b.url and "↓" or "N/A"
        return "Unread"
    end
    if not b.state then
        local ok, data = pcall(BookList.getBookInfo,b.path)
        data = ok and data or {}
        b.state = status[data.status] or "Unread"
        b.percent = min(100,max(0,floor((tonumber(data.percent_finished) or 0)*100+0.5)))
        if data.status=="reading" and data.percent_finished==0 then b.state="Unread" end
        b.badge = b.state=="Finished" and "Read" or b.state=="Unread" and "New" or b.percent.."%"
    end
    return b.state
end

function View:init()
    self.page,self.filter,self.query = 1,filters[1],""
    self.images,self.hits = {},{}
    if not self.results then self:recentBooks() self:updateStorage() end
    self.key_events.ShelfExit = {{"Back"}}
    self:layout()
end
function View:updateStorage()
    local ok,total,free=pcall(function() return require("ffi/util").df("/mnt/us") end)
    if ok and total and free and total>0 and free>=0 and free<=total then
        self.storage=string.format("%.2f / %.2f GB",(total-free)/1e9,total/1e9)
    end
end
function View:recentBooks()
    local recent = {}
    for _,entry in ipairs(History.hist or {}) do
        if entry.file then recent[entry.file] = entry.time end
    end
    for _,b in ipairs(self.books) do b.recent = recent[b.path] or b.time or 0 end
end

function View:layout()
    self:release()
    self.w,self.h = Screen:getWidth(),Screen:getHeight()
    self.dimen = Geom:new{x=0,y=0,w=self.w,h=self.h}
    self.ges_events = {
        ShelfTap={Range:new{ges="tap",range=self.dimen}},
        ShelfSwipe={Range:new{ges="swipe",range=self.dimen}},
    }
    if not self.results then self.ges_events.ShelfHold={Range:new{ges="hold",range=self.dimen}} end
    self.unit = min(self.w/600,self.h/800)
    self:selectBooks()
end

function View:selectBooks()
    self.pendingCover=nil
    local selected = {}
    local q = self.query:lower()
    for _,b in ipairs(self.books) do
        if (q=="" or (b.title.." "..b.author):lower():find(q,1,true))
            and (self.filter==filters[1] or progress(b)==self.filter) then
            selected[#selected+1] = b
        end
    end
    table.sort(selected,function(a,b)
        if prefs.sort=="Recent" and a.recent~=b.recent then return a.recent>b.recent end
        if prefs.sort=="Author" and a.author~=b.author then
            if a.author:lower()~=b.author:lower() then return a.author:lower()<b.author:lower() end
        end
        if a.title:lower()~=b.title:lower() then return a.title:lower()<b.title:lower() end
        return tostring(a.path or a.uuid)<tostring(b.path or b.uuid)
    end)
    self.selected = selected
    local portrait = self.h>=self.w
    self.cols = prefs.mode=="List" and 1 or portrait and 3 or 4
    self.rows = prefs.mode=="List" and (portrait and 5 or 4) or 2
    self.per = self.rows*self.cols
    self.pages = max(1,math.ceil(#selected/self.per))
    self.page = min(self.pages,max(1,self.page))
    -- Keep scaled images only for books still visible in the same layout.
    local visible={}
    for i=(self.page-1)*self.per+1,min(self.page*self.per,#selected) do
        if selected[i].path then visible[selected[i].path]=true end
    end
    for path,img in pairs(self.images) do
        if self.mode~=prefs.mode or not visible[path] then
            if img then img:free() end
            self.images[path]=nil
        end
    end
    self.mode=prefs.mode
    if self.account then self.account.covers(self) end
end

function View:release()
    self.pendingCover=nil
    if self.account then self.account.dropCovers(self) end
    for _,img in pairs(self.images) do if img then img:free() end end
    self.images = {}
end

function View:refresh(reset)
    self.popup = nil
    if reset then self.page=1 self:selectBooks() end
    UI:setDirty(self,"ui",self.dimen)
end

function View:move(delta)
    local n=min(self.pages,max(1,self.page+delta))
    if n~=self.page then self.page=n self:release() if self.account then self.account.covers(self) end self:refresh() end
end

-- Paint the shelf immediately. Run at most one decode per pass through the
-- event loop, and discard scheduled work when the page or layout changes.
function View:tile(b,w,h)
    local key=b.path or b.uuid
    if self.images[key]~=nil then return self.images[key] end
    if self.pendingCover or self.closed or (b.remote and not b.picture) then return false end
    local request={}
    self.pendingCover=request
    UI:scheduleIn(0.04,function()
        if self.closed or self.pendingCover~=request then return end
        self.pendingCover=nil
        self:cover(b,w,h)
        UI:setDirty(self,"ui",self.dimen)
    end)
    return false
end

function View:cover(b,w,h)
    if b.remote and not b.picture then return false end
    local key=b.path or b.uuid
    if self.images[key]==nil then
        local ok,img=pcall(function()
            local cover,cached
            if not b.remote then
                local ok,file=pcall(Cache.lookup,b)
                if ok then cached=file end
            elseif b.cached then
                cached=b.picture
            end
            if cached then
                local ok,image=pcall(function() return require("ui/renderimage"):renderImageFile(cached,false) end)
                if ok then cover=image end
                if not cover then
                    pcall(Cache.forget,b)
                    if b.remote then
                        b.picture,b.cached=nil,nil
                        self.account.covers(self)
                        return
                    end
                end
            end
            if not cover then
                if b.remote then
                    cover=require("ui/renderimage"):renderImageFile(b.picture,false)
                else
                    cover=BookInfo:getCoverImage(self.owner.document,b.path)
                end
                if not cover then return false end
                if not self.results then pcall(Cache.store,b,cover) end
            end
            local factor=min(w/cover:getWidth(),h/cover:getHeight())
            local image=Image:new{image=cover,width=max(1,floor(cover:getWidth()*factor)),
                height=max(1,floor(cover:getHeight()*factor)),image_disposable=true,dithered=true}
            image:getSize()
            return image
        end)
        if not (b.remote and not b.picture) then self.images[key]=ok and img or false end
    end
    return self.images[key]
end

function View:search()
    local dlg
    local function submit()
        self.query=dlg:getInputText()
        UI:close(dlg)
        self:refresh(true)
    end
    dlg=require("ui/widget/inputdialog"):new{title="Search by title or author",input=self.query,
        buttons={{{text="Cancel",callback=function() UI:close(dlg) end},
        {text="Search",is_enter_default=true,callback=submit}}}}
    UI:show(dlg)
    dlg:onShowKeyboard()
end

function View:open(b)
    if b.remote then return self.account.download(self,b) end
    UI:close(self)
    if self.owner.document and self.owner.document.file==b.path then return end
    UI:nextTick(function() require("apps/reader/readerui"):showReader(b.path) end)
end

function View:onShelfHold(_,ges)
    if self.busy or self.popup or self.results then return true end
    for _,r in ipairs(self.hits) do
        local b=r[6]
        if b and not b.remote and ges.pos.x>=r[1] and ges.pos.y>=r[2]
                and ges.pos.x<r[3] and ges.pos.y<r[4] then
            require("shelfactions").show(self,b)
            break
        end
    end
    return true
end

function View:onShelfTap(_,ges)
    if self.busy then if ges.pos.x>self.w-math.floor(145*self.unit) and ges.pos.y<math.floor(68*self.unit) then self.account.cancel() end return true end
    for i=#self.hits,1,-1 do
        local r=self.hits[i]
        if ges.pos.x>=r[1] and ges.pos.y>=r[2] and ges.pos.x<r[3] and ges.pos.y<r[4] then
            r[5]()
            break
        end
    end
    return true
end

function View:onShelfSwipe(_,ges)
    if self.busy then return true end
    if self.popup then self:refresh()
    elseif ges.direction=="west" then self:move(1)
    elseif ges.direction=="east" then self:move(-1)
    end
    return true
end
-- Only an explicit arrow or a physical Back key exits the shelf.
function View:onBack() return true end
function View:onShelfExit()
    if self.busy then self.account.cancel() return true end
    if self.popup then self:refresh() else UI:close(self) end
    return true
end
function View:onCloseWidget()
    self.closed=true
    if self.busy then self.account.cancel() end
    self:release()
    UI:setDirty(nil,"ui")
end
function View:onScreenResize() self:layout() self:refresh() end

function View:paintTo(bb)
    local w,h=self.w,self.h
    local function u(n) return max(1,floor(n*self.unit)) end
    local pad,bar,tool,foot=u(22),u(68),u(56),u(54)
    local top=bar+tool
    self.hits={}
    local function hit(x,y,ww,hh,fn,book) table.insert(self.hits,{x,y,x+ww,y+hh,fn,book}) end
    local function rect(x,y,ww,hh,c) bb:paintRect(floor(x),floor(y),floor(ww),floor(hh),c) end
    local function label(s,x,y,width,size,bold,align,color)
        local t=Text:new{text=s,face=Font:getFace("cfont",size),bold=bold or false,
            fgcolor=color or black,max_width=floor(width)}
        local dim=t:getSize()
        if align=="right" then x=x+width-dim.w elseif align=="center" then x=x+(width-dim.w)/2 end
        t:paintTo(bb,floor(x),floor(y-dim.h/2))
        t:free()
    end
    local function arrow(x,y,dir)
        for i=0,u(8) do
            rect(x+dir*i,y-i,u(2),u(2),black)
            rect(x+dir*i,y+i,u(2),u(2),black)
        end
    end
    rect(0,0,w,h,white)
    arrow(pad,bar/2,1)
    if self.results then return self:paintResults(bb,u,hit,rect,label,arrow,pad,bar,foot) end
    label("Library",pad+u(34),bar/2,w-u(410),27,true)
    hit(0,0,u(52),bar,function() self:onShelfExit() end)
    local searchx=w-u(206)
    label("Add Book",searchx-u(136),bar/2,u(115),18,true,"center")
    hit(searchx-u(145),0,u(130),bar,function() require("shelfdiscover").open(self) end)
    local cx,cy=searchx+u(18),floor(bar/2)-u(3)
    for i=0,359 do
        local a=math.rad(i)
        rect(cx+u(8)*math.cos(a),cy+u(8)*math.sin(a),u(2),u(2),black)
    end
    for i=u(6),u(14) do rect(cx+i,cy+i,u(2),u(2),black) end
    label("Search",searchx+u(39),bar/2,u(80),18)
    hit(searchx-u(8),0,u(134),bar,function() self:search() end)
    rect(w-u(80),u(16),1,bar-u(32),line)
    for i=-1,1 do rect(w-u(43),bar/2+i*u(11)-u(3),u(6),u(6),black) end
    hit(w-u(80),0,u(80),bar,function() self.more() end)
    rect(0,bar-1,w,1,line)
    local active=self.filter~=filters[1] or self.query~=""
    local title=self.query~="" and ("×  "..self.query) or self.filter~=filters[1] and ("×  "..self.filter) or "Downloaded"
    if active or not self.account then
        label(title,pad,bar+tool/2,w-u(275),17,true)
    else
        label("All",pad,bar+tool/2,u(56),17,self.all,nil,self.all and black or muted)
        rect(u(76),bar+u(16),1,tool-u(32),line)
        label("Downloaded",u(95),bar+tool/2,w-u(335),17,not self.all,nil,self.all and muted or black)
        rect(self.all and pad or u(95),top-u(4),self.all and u(30) or u(108),u(3),black)
        hit(0,bar,u(76),tool,function() self.account.switch(self,true) end)
        hit(u(76),bar,u(150),tool,function() self.account.switch(self,false) end)
    end
    if active then hit(0,bar,u(225),tool,function() self.query="" self.filter=filters[1] self:refresh(true) end) end
    for i,name in ipairs({"Filter","Sort"}) do
        local x=w-(3-i)*u(112)-u(6)
        local y=bar+tool/2
        for j=-1,1 do
            local yy=y+j*u(6)
            rect(x+u(10),yy,u(i==1 and 19 or 15-j*5),u(2),black)
            if i==1 then rect(x+u(j==0 and 22 or 14),yy-u(2),u(4),u(6),black) end
        end
        label(name,x+u(38),y,u(72),17,self.popup==name)
        hit(x,bar,i==2 and w-x or u(112),tool,function() self.popup=name UI:setDirty(self,"ui",self.dimen) end)
    end
    rect(0,top-1,w,1,line)
    local gap=u(18)
    local cw=floor((w-2*pad-(self.cols-1)*gap)/self.cols)
    local ch=floor((h-top-foot)/self.rows)
    local first=(self.page-1)*self.per
    for i=0,min(self.per,#self.selected-first)-1 do
        local b=self.selected[first+i+1]
        progress(b)
        local x=pad+(i%self.cols)*(cw+gap)
        local y=top+floor(i/self.cols)*ch
        local grid=prefs.mode=="Grid"
        local bh=ch-u(24)
        local bw=grid and cw or floor(bh*0.7)
        local img=self:tile(b,bw,bh)
        local iw,ih=img and img.width or bw,img and img.height or bh
        local ix,iy=x+floor((bw-iw)/2),y+floor((ch-ih)/2)
        if img then img:paintTo(bb,ix,iy)
        else
            rect(ix,iy,iw,ih,BB.COLOR_GRAY_E)
            rect(ix+u(6),iy,u(2),ih,line)
            label(grid and b.title or b.format:upper(),ix+u(12),iy+ih*0.46,iw-u(20),16,true,"center")
            if grid then label(b.author,ix+u(12),iy+ih*0.62,iw-u(20),14,false,"center") end
        end
        bb:paintBorder(ix,iy,iw,ih,1,muted)
        if grid then
            local badge=min(iw,u(52))
            rect(ix+iw-badge,iy,badge,u(28),black)
            label(b.badge,ix+iw-badge,iy+u(14),badge,13,true,"center",white)
            if b.percent>0 then
                rect(ix,iy+ih-u(5),iw,u(5),line)
                rect(ix,iy+ih-u(5),iw*b.percent/100,u(5),black)
            end
        else
            local tx=x+bw+gap
            label(b.title,tx,y+ch*0.32,cw-bw-gap,20,true)
            label(b.author,tx,y+ch*0.55,cw-bw-gap,16,false,nil,muted)
            label(b.format:upper().."   ·   "..b.badge,tx,y+ch*0.77,cw-bw-gap,14,false,nil,muted)
            rect(pad,y+ch-1,w-2*pad,1,line)
        end
        -- Do not turn the margins, row gaps or letterboxing into book taps.
        if grid then
            hit(ix,iy,iw,ih,function() self:open(b) end,b)
        else
            hit(x,y+u(8),cw,ch-u(16),function() self:open(b) end,b)
        end
    end
    if #self.selected==0 then
        label(active and "No matching books" or "No downloads yet",0,h/2,w,22,true,"center")
        if active then
            label("Clear search and filters",0,h/2+u(46),w,17,false,"center")
            hit(0,h/2,w,u(82),function() self.query="" self.filter=filters[1] self:refresh(true) end)
        end
    end
    rect(0,h-foot,w,1,line)
    local fy=h-foot/2
    label(#self.selected..(#self.selected==1 and " book" or " books"),pad,fy,w/3-pad,15,false,nil,muted)
    if self.storage then label(self.storage,w/3,fy,w/3,14,false,"center",muted) end
    label(self.page.." of "..self.pages,w-u(158),fy,u(104),15,false,"center")
    if self.page>1 then arrow(w-u(185),fy,1) hit(w-u(220),h-foot,u(70),foot,function() self:move(-1) end) end
    if self.page<self.pages then arrow(w-u(26),fy,-1) hit(w-u(70),h-foot,u(70),foot,function() self:move(1) end) end
    if self.busy then
        rect(0,0,w,bar,white)
        label(self.busy,pad,bar/2,w-u(150),20,true)
        label("Cancel",w-u(128),bar/2,u(106),18,true,"right")
    end
    if self.popup then
        local sort=self.popup=="Sort"
        local choices=sort and {"Grid","List","Recent","Title","Author"} or filters
        local ww,rh=u(218),u(54)
        local x=w-ww-u(sort and 12 or 116)
        local y=top-u(4)
        local hh=rh*#choices
        hit(0,0,w,h,function() self:refresh() end)
        rect(x+u(4),y+u(4),ww,hh,muted)
        rect(x,y,ww,hh,white)
        bb:paintBorder(x,y,ww,hh,1,black)
        for i,name in ipairs(choices) do
            local yy=y+(i-1)*rh
            local checked=name==prefs.mode or name==prefs.sort or name==self.filter
            label(name,x+u(18),yy+rh/2,ww-u(60),18,checked)
            if checked then label("✓",x+ww-u(46),yy+rh/2,u(36),19,true,"center") end
            if sort and i==3 then rect(x,yy,ww,1,line) end
            hit(x,yy,ww,rh,function()
                if not sort then self.filter=name elseif i<3 then prefs.mode=name else prefs.sort=name end
                self:refresh(true)
            end)
        end
    end
end
return View
