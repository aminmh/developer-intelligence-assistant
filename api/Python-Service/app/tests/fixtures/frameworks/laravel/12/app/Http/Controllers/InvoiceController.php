<?php

namespace App\Http\Controllers;

class InvoiceController extends Controller
{
    public function index()
    {
        return view('orders.index');
    }

    public function show(string $invoice)
    {
        return view('orders.index');
    }
}
