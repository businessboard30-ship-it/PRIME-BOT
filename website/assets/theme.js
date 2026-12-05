/* The site now has one calm light look (same as the catalogue site). This only clears the old colour-theme choice
   that earlier visitors saved, so nothing stale lingers in their browser. */
(function(){"use strict";try{localStorage.removeItem("prime-theme")}catch(e){}document.documentElement.removeAttribute("data-theme")})();
