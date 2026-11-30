import { createApp } from 'vue';
import App from './App.vue';
import { installBrowserReporting } from './bugReporting';
import './index.css';

const app = createApp(App);
installBrowserReporting(app);
app.mount('#root');
