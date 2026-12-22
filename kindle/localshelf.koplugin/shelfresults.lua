-- Search order belongs to the server. Append batches without moving existing tiles.
local UI=require("ui/uimanager")
local BB=require("ffi/blitbuffer")
local View=require("shelfview")
local Grid=View:extend{results=true}
local floor,min,max=math.floor,math.min,math.max
local black,white,gray,line=BB.COLOR_BLACK,BB.COLOR_WHITE,BB.COLOR_GRAY_4,BB.COLOR_GRAY_B

local providers={"Both","Z-Library","Prowlarr"}

function Grid:filterSource(source)
    if self.source==source then return end
    self.source=source
    self.page=1
    self:selectBooks()
    self:refresh()
end

function Grid:includeNew()
    if self.source=="Both" then
        self.selected=self.books
    else
        for i=self.included+1,#self.books do
            local row=self.books[i]
            if row.source==self.source then self.selected[#self.selected+1]=row end
        end
    end
    self.included=#self.books
    self.pages=max(1,math.ceil(#self.selected/self.per))
end

function Grid:selectBooks()
    local portrait=self.h>=self.w
    self.cols=self.match and (portrait and 2 or 3) or (portrait and 3 or 4)
    self.rows=self.match and portrait and 3 or 2
    self.per=self.cols*self.rows
    self.source=self.source or "Both"
    self.included,self.selected=0,{}
    self:includeNew()
    self.page=min(self.page,self.pages)
    if not self.match then self.account.covers(self) end
end

function Grid:update(more,warning)
    self.moreResults,self.warning=more,warning
    self:includeNew()
    self:refresh()
end

function Grid:onShelfSwipe(...)
    if self.waiting then return true end
    return View.onShelfSwipe(self,...)
end
function Grid:onShelfExit()
    if self.waiting then self.background() return true end
    return View.onShelfExit(self)
end

function Grid:paintResults(bb,u,hit,rect,label,arrow,pad,bar,foot)
    local w,h=self.w,self.h
    local match=self.match
    local top=bar+u(30)
    local left=u(58)
    hit(0,0,left,top,function() self:onShelfExit() end)
    if self.waiting then
        label("Add Book",left,bar/2,w-left-pad,22,true)
        rect(0,bar-1,w,1,line)
        local x=floor(w*0.11)
        local width=w-2*x
        label(self.waiting,x,h*0.28,width,21,true,"center")
        label(self.torrent and "Prowlarr · qBittorrent" or "Z-Library",x,h*0.34,width,16,false,"center",gray)
        local steps={"Waiting to download","Downloading book","Importing into Calibre","Updating your library"}
        if self.torrent then
            steps[1]=self.transferStatus=="submitting" and "Waiting for qBittorrent" or "Queued in qBittorrent"
            if self.percent then
                steps[2]=self.percent==0 and "Waiting for data" or self.percent==100 and "Finishing download" or "Downloading book"
                local y=floor(h*0.74)
                local track=width-u(76)
                rect(x,y-u(5),track,u(10),line)
                if self.percent>0 then rect(x,y-u(5),track*self.percent/100,u(10),black) end
                label(self.percent.."%",x+track,y,u(76),18,true,"right")
            end
        end
        for i,text in ipairs(steps) do
            local y=h*0.43+(i-1)*u(52)
            local active=i==self.step
            rect(x,y-u(15),u(30),u(30),i<=self.step and black or line)
            label(i<self.step and "✓" or tostring(i),x,y,u(30),15,true,"center",white)
            label(text..(active and "…" or ""),x+u(46),y,width-u(46),18,active,nil,active and black or gray)
        end
        local y=floor(h*0.81)
        bb:paintBorder(x,y,width,u(56),1,black)
        label("Continue in background",x,y+u(28),width,17,true,"center")
        hit(x,y,width,u(56),self.background)
        return
    end
    if match and match.picture then
        local img=self:tile(match,u(50),top-u(14))
        if img then
            img:paintTo(bb,left,floor((top-img.height)/2))
            left=left+img.width+u(12)
        end
    end
    local switch=self.browse or self.exact
    local exactWidth=switch and u(158) or 0
    label(match and match.title or "Add Book",left,top*0.34,w-left-pad-exactWidth,22,true)
    local subtitle=self.warning or (match and (self.moreResults and "Searching…" or "Choose a file") or self.term)
    label(subtitle,left,top*0.71,w-left-pad-exactWidth,15,false,nil,gray)
    if switch then
        label(self.browse and "Book covers" or "All files",w-pad-exactWidth,top/2,exactWidth,17,true,"right")
        hit(w-pad-exactWidth,0,pad+exactWidth,top,switch)
    end
    if self.warning then
        hit(left,top/2,w-left-pad-exactWidth,top/2,function()
            UI:show(require("ui/widget/infomessage"):new{text=self.warning})
        end)
    end
    rect(0,top-1,w,1,line)
    if match then
        local height=u(48)
        for i,source in ipairs(providers) do
            local x=floor((i-1)*w/3)
            local width=floor(i*w/3)-x
            local selected=self.source==source
            label(source,x,top+height/2,width,16,selected,"center",selected and black or gray)
            if selected then rect(x+pad,top+height-u(4),width-2*pad,u(4),black) end
            hit(x,top,width,height,function() self:filterSource(source) end)
        end
        top=top+height
        rect(0,top-1,w,1,line)
    end
    local gap=u(14)
    local cw=floor((w-2*pad-(self.cols-1)*gap)/self.cols)
    local ch=floor((h-top-foot-(self.rows+1)*gap)/self.rows)
    local first=(self.page-1)*self.per
    for i=0,min(self.per,#self.selected-first)-1 do
        local row=self.selected[first+i+1]
        local x=pad+(i%self.cols)*(cw+gap)
        local y=top+gap+floor(i/self.cols)*(ch+gap)
        if match then
            local inset=u(13)
            local tx,tw=x+inset,cw-2*inset
            local badge=min(u(104),floor(tw*0.48))
            local mid=y+floor(ch*0.18)
            bb:paintBorder(x,y,cw,ch,1,gray)
            rect(tx,mid-u(15),badge,u(30),black)
            label(row.kind,tx,mid,badge,15,true,"center",white)
            label(row.sizeText,tx+badge+u(4),mid,tw-badge-u(4),15,true,"right")
            label(row.name,tx,y+ch*0.42,tw,18,true)
            label(row.detail,tx,y+ch*0.61,tw,15,false,nil,gray)
            rect(tx,y+ch*0.73,tw,1,line)
            label(row.source,tx,y+ch*0.86,tw*0.56,15,true)
            label(row.seeds,tx+tw*0.56,y+ch*0.86,tw*0.44,14,false,"right",gray)
        else
            local bh=ch-u(56)
            local bw=min(cw,floor(bh*0.72))
            local img=self:tile(row,bw,bh)
            local iw,ih=img and img.width or bw,img and img.height or bh
            local ix,iy=x+floor((cw-iw)/2),y+floor((bh-ih)/2)
            if img then img:paintTo(bb,ix,iy)
            else
                rect(ix,iy,iw,ih,BB.COLOR_GRAY_E)
                rect(ix+u(7),iy,u(2),ih,line)
                label(row.title,ix+u(14),iy+ih*0.45,iw-u(21),16,true,"center")
                if row.year then label(tostring(row.year),ix,iy+ih*0.66,iw,14,false,"center") end
            end
            bb:paintBorder(ix,iy,iw,ih,1,gray)
            label(row.title,x,y+bh+u(18),cw,16,true,"center")
            label(row.author or "",x,y+bh+u(41),cw,14,false,"center",gray)
        end
        hit(x,y,cw,ch,function() self.choose(row) end)
    end
    if #self.selected==0 then
        label(self.moreResults and "Looking for files…" or "No files found",pad,h/2,w-2*pad,21,true,"center")
    end
    rect(0,h-foot,w,1,line)
    local fy=h-foot/2
    local noun=match and "file" or "book"
    label(#self.selected.." "..noun..(#self.selected==1 and "" or "s")..(self.moreResults and " · Searching…" or ""),
        pad,fy,w/2,15,false,nil,gray)
    label(self.page.." of "..self.pages,w-u(158),fy,u(104),15,false,"center")
    if self.page>1 then arrow(w-u(185),fy,1) hit(w-u(220),h-foot,u(70),foot,function() self:move(-1) end) end
    if self.page<self.pages then arrow(w-u(26),fy,-1) hit(w-u(70),h-foot,u(70),foot,function() self:move(1) end) end
    if self.busy then
        rect(0,0,w,bar,white)
        label(self.busy,pad,bar/2,w-u(150),20,true)
        label("Cancel",w-u(128),bar/2,u(106),18,true,"right")
    end
end
return Grid
