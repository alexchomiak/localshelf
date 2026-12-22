local M={}
M.formats={"epub","pdf","azw3","mobi","cbz","fb2","txt"}
function M.parse(file)
    local stem,ext=file:match("^(.+)%.(%w+)$")
    if not ext then return end
    for _,f in ipairs(M.formats) do
        if ext:lower()==f then
            local a,t=stem:match("^(.-) %- (.+)$")
            return {author=a or "Unknown",title=t or stem,format=f}
        end
    end
end
function M.key(a,t) return (a.." "..t):lower():gsub("[%p%s]","") end
function M.choose(book)
    for _,f in ipairs(M.formats) do
        local u=(type(book.main_format)=="table" and book.main_format[f]) or
            (type(book.other_formats)=="table" and book.other_formats[f])
        if type(u)=="string" and u:match("^/get/") and not u:find("[%c%s]") and not u:find("..",1,true) then return f,u end
    end
end
function M.tab(order)
    for _,v in ipairs(order) do if v=="localshelf" then return end end
    for i,v in ipairs(order) do if v=="search" then table.insert(order,i+1,"localshelf") return end end
    table.insert(order,"localshelf")
end
return M
