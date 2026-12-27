import {readFileSync,writeFileSync,mkdirSync,copyFileSync} from 'node:fs';
const root='node_modules/prismjs';
const languages=['core','markup','css','clike','javascript','typescript','jsx','tsx','c','cpp','csharp','python','java','rust','swift','bash','json','go','sql'];
mkdirSync('web/vendor',{recursive:true});
writeFileSync('web/vendor/prism.js',languages.map(name=>readFileSync(`${root}/components/prism-${name}.min.js`,'utf8')).join('\n'));
copyFileSync(`${root}/LICENSE`,'web/vendor/Prism-LICENSE');
