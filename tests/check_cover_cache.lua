-- Run from the KOReader directory with a temporary root containing cache/.
require("setupkoenv")
local dir=arg[1]
assert(dir:match("^/tmp/localshelf%-grid%.%w+$"))
package.path=dir.."/?.lua;"..package.path
package.loaded.datastorage={getDataDir=function()return dir end}
package.loaded.device={hasColorScreen=function()return false end,screen={isColorEnabled=function()return false end}}
package.loaded.shelfconfig={calibre="fixture.example"}
local options={}
G_reader_settings={readSetting=function(_,k)return options[k] end,saveSetting=function(_,k,v)options[k]=v end,
    isTrue=function()return false end}
local bb=require("ffi/blitbuffer")
local cover=bb.new(800,1200,bb.TYPE_BB8)
cover:fill(bb.COLOR_WHITE)
cover:paintRect(50,50,300,300,bb.COLOR_BLACK)
local cache=require("shelfcache")
local book={path=dir.."/shelfview.lua"}
local remote={remote=true,uuid="fixture",thumb="/get/thumb/1",stamp="v1"}
assert(not cache.enabled())
cache.store(book,cover)
cache.store(remote,cover)
assert(cache.lookup(book) and not cache.lookup(remote))
package.loaded.shelfcache=nil
cache=require("shelfcache")
local img=assert(require("ui/renderimage"):renderImageFile(cache.lookup(book),false))
assert(img:getWidth()==600 and img:getHeight()==900)
img:free()
cache.setEnabled(true)
cache.store(remote,cover)
assert(cache.lookup(remote))
remote.stamp="v2"
assert(not cache.lookup(remote))
remote.stamp="v1"
cache.setEnabled(false)
cache.setEnabled(true)
assert(not cache.lookup(remote) and cache.lookup(book))
cache.forget(book)
assert(not cache.lookup(book))
cover:free()
print("Passed native JPEG cache round trip, reload, opt-in, invalidation and cleanup")
