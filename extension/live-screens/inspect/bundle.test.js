const test = require('node:test');
const assert = require('node:assert/strict');
const { classesIn, fileOf } = require('./bundle.js');

// Copied from main.js of an Angular 15.0 development build (`ng build --configuration development`).
const SCRIPT = String.raw`/***/ 3485:
/*!************************!*\
  !*** ./src/app/app.ts ***!
  \************************/
/***/ ((__unused_webpack_module, __webpack_exports__, __webpack_require__) => {

__webpack_require__.r(__webpack_exports__);
/* harmony export */ __webpack_require__.d(__webpack_exports__, {
/* harmony export */   "App": () => (/* binding */ App)
/* harmony export */ });
/* harmony import */ var _orders_orders_page_component__WEBPACK_IMPORTED_MODULE_0__ = __webpack_require__(/*! ./orders/orders-page.component */ 9737);
/* harmony import */ var _angular_core__WEBPACK_IMPORTED_MODULE_1__ = __webpack_require__(/*! @angular/core */ 2560);


class App {
  static {
    this.ɵfac = function App_Factory(t) {
      return new (t || App)();
    };
  }
  static {
    this.ɵcmp = /*@__PURE__*/_angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵdefineComponent"]({
      type: App,
      selectors: [["app-root"]],
      standalone: true,
      features: [_angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵStandaloneFeature"]],
      decls: 4,
      vars: 0,
      consts: [["data-t", "src/app/app.ts#App"]],
      template: function App_Template(rf, ctx) {
        if (rf & 1) {
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelementStart"](0, "div")(1, "header", 0);
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵtext"](2, "Shop");
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelementEnd"]();
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelement"](3, "app-orders-page");
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelementEnd"]();
        }
      },
      dependencies: [_orders_orders_page_component__WEBPACK_IMPORTED_MODULE_0__.OrdersPageComponent],
      encapsulation: 2
    });
  }
}

/***/ }),

/***/ 7237:
/*!*******************************************!*\
  !*** ./src/app/orders/badge.component.ts ***!
  \*******************************************/
/***/ ((__unused_webpack_module, __webpack_exports__, __webpack_require__) => {

__webpack_require__.r(__webpack_exports__);
/* harmony export */ __webpack_require__.d(__webpack_exports__, {
/* harmony export */   "BadgeComponent": () => (/* binding */ BadgeComponent)
/* harmony export */ });
/* harmony import */ var _angular_core__WEBPACK_IMPORTED_MODULE_0__ = __webpack_require__(/*! @angular/core */ 2560);

class BadgeComponent {
  constructor() {
    this.text = '';
  }
  static {
    this.ɵfac = function BadgeComponent_Factory(t) {
      return new (t || BadgeComponent)();
    };
  }
  static {
    this.ɵcmp = /*@__PURE__*/_angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵdefineComponent"]({
      type: BadgeComponent,
      selectors: [["order-badge"]],
      inputs: {
        text: "text"
      },
      standalone: true,
      features: [_angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵStandaloneFeature"]],
      decls: 2,
      vars: 1,
      consts: [["data-t", "src/app/orders/badge.component.ts#BadgeComponent"]],
      template: function BadgeComponent_Template(rf, ctx) {
        if (rf & 1) {
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵelementStart"](0, "b", 0);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵtext"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵelementEnd"]();
        }
        if (rf & 2) {
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵadvance"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵtextInterpolate"](ctx.text);
        }
      },
      encapsulation: 2
    });
  }
}

/***/ }),

/***/ 8217:
/*!***********************************************!*\
  !*** ./src/app/orders/order-row.component.ts ***!
  \***********************************************/
/***/ ((__unused_webpack_module, __webpack_exports__, __webpack_require__) => {

__webpack_require__.r(__webpack_exports__);
/* harmony export */ __webpack_require__.d(__webpack_exports__, {
/* harmony export */   "OrderRowComponent": () => (/* binding */ OrderRowComponent)
/* harmony export */ });
/* harmony import */ var _badge_component__WEBPACK_IMPORTED_MODULE_0__ = __webpack_require__(/*! ./badge.component */ 7237);
/* harmony import */ var _angular_core__WEBPACK_IMPORTED_MODULE_1__ = __webpack_require__(/*! @angular/core */ 2560);


const _c0 = ["orderRow", ""];
class OrderRowComponent {
  constructor() {
    this.id = 0;
  }
  static {
    this.ɵfac = function OrderRowComponent_Factory(t) {
      return new (t || OrderRowComponent)();
    };
  }
  static {
    this.ɵcmp = /*@__PURE__*/_angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵdefineComponent"]({
      type: OrderRowComponent,
      selectors: [["li", "orderRow", ""]],
      inputs: {
        id: "id"
      },
      standalone: true,
      features: [_angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵStandaloneFeature"]],
      attrs: _c0,
      decls: 3,
      vars: 1,
      consts: [["data-t", "src/app/orders/order-row.component.ts#OrderRowComponent"], ["text", "paid"]],
      template: function OrderRowComponent_Template(rf, ctx) {
        if (rf & 1) {
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelementStart"](0, "span", 0);
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵtext"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelementEnd"]();
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵelement"](2, "order-badge", 1);
        }
        if (rf & 2) {
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵadvance"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_1__["ɵɵtextInterpolate1"]("Order ", ctx.id, "");
        }
      },
      dependencies: [_badge_component__WEBPACK_IMPORTED_MODULE_0__.BadgeComponent],
      encapsulation: 2
    });
  }
}

/***/ }),

/***/ 7398:
/*!******************************************!*\
  !*** ./src/app/users/badge.component.ts ***!
  \******************************************/
/***/ ((__unused_webpack_module, __webpack_exports__, __webpack_require__) => {

__webpack_require__.r(__webpack_exports__);
/* harmony export */ __webpack_require__.d(__webpack_exports__, {
/* harmony export */   "BadgeComponent": () => (/* binding */ BadgeComponent)
/* harmony export */ });
/* harmony import */ var _angular_core__WEBPACK_IMPORTED_MODULE_0__ = __webpack_require__(/*! @angular/core */ 2560);

class BadgeComponent {
  constructor() {
    this.text = '';
  }
  static {
    this.ɵfac = function BadgeComponent_Factory(t) {
      return new (t || BadgeComponent)();
    };
  }
  static {
    this.ɵcmp = /*@__PURE__*/_angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵdefineComponent"]({
      type: BadgeComponent,
      selectors: [["user-badge"]],
      inputs: {
        text: "text"
      },
      standalone: true,
      features: [_angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵStandaloneFeature"]],
      decls: 2,
      vars: 1,
      consts: [["data-t", "src/app/users/badge.component.ts#BadgeComponent"]],
      template: function BadgeComponent_Template(rf, ctx) {
        if (rf & 1) {
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵelementStart"](0, "i", 0);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵtext"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵelementEnd"]();
        }
        if (rf & 2) {
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵadvance"](1);
          _angular_core__WEBPACK_IMPORTED_MODULE_0__["ɵɵtextInterpolate"](ctx.text);
        }
      },
      encapsulation: 2
    });
  }
}

/***/ }),

`;

test('classes are read with the path the dev server gives their module', () => {
  assert.deepEqual(classesIn(SCRIPT).map((item) => [item.name, item.file]), [['App', 'src/app/app.ts'], ['BadgeComponent', 'src/app/orders/badge.component.ts'],
    ['OrderRowComponent', 'src/app/orders/order-row.component.ts'], ['BadgeComponent', 'src/app/users/badge.component.ts']]);
  assert.deepEqual(classesIn('no modules here'), []);
  assert.deepEqual(classesIn('/*!***!*\\\n  !*** ./node_modules/ui/badge.js ***!\n  \\***/\nclass Badge {}'), []);
});

test('the selector tells two classes of one name apart, and an uncertain answer is not given', () => {
  const classes = classesIn(SCRIPT);
  assert.equal(fileOf(classes, { name: 'BadgeComponent', selector: 'user-badge' }), 'src/app/users/badge.component.ts');
  assert.equal(fileOf(classes, { name: 'OrderRowComponent', selector: 'li[orderRow]' }), 'src/app/orders/order-row.component.ts');
  assert.equal(fileOf(classes, { name: 'BadgeComponent' }), undefined);
  assert.equal(fileOf(classes, { name: 'Missing', selector: 'x' }), undefined);
});
