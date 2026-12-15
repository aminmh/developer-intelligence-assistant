import { Component, OnInit } from '@angular/core';
import { HttpClient } from '@angular/common/http';

@Component({
  selector: 'app-orders',
  template: '<h1>Orders</h1><ul><li *ngFor="let order of orders">#{{ order.id }}: {{ order.total }}</li></ul>'
})
export class OrdersComponent implements OnInit {
  orders: { id: number; total: number }[] = [];

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.http.get<{ id: number; total: number }[]>('/api/orders').subscribe(orders => this.orders = orders);
  }
}
